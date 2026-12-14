"""Pinning regression for GPU offload validation NVIDIA part 2:
`compile_info[..., target=A100.target]` refuses a kernel whose comptime assert
is false for the NVIDIA target.

`compile_offload_bundle_order.mojo` asks the compiler to build each kernel for
`A100.target`. A kernel that declares

    comptime assert not is_nvidia_gpu(), "<kern> is not supported on NVIDIA GPU"

must be refused with `constraint failed: <kern> is not supported on NVIDIA
GPU`, and when a module carries several such kernels the diagnostics appear in
mangled-name order, one per kernel. Pinned here on both paths:

- Parser: a keyword bracket that leads with a positional (`compile_info[k,
  emission_kind="llvm", target=A100.target]`) keeps the `target` name, which is
  what made `target=` unreadable to every consumer before this fix.
- Interpreter (`fire.py run`) and compiled path (`fire.py build`) on a probe
  whose kernels are declared in shuffled source order: each prints the three
  refusals in mangled-name order (`alpha_kern`, `yy`, `zebra_kern`), exits
  non-zero, and shows no Python traceback.
- A kernel whose assert is true for the NVIDIA target (`not is_amd_gpu()`) is
  not refused.
- Without `target=` (host compilation) the same kernels are not refused: the
  probe runs and exits 0.

Each run goes through `tools/memslot.py --gb 8`.

Quick test: this file only.
"""

import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
MEMSLOT = os.path.join(HERE, 'tools', 'memslot.py')
sys.path.insert(0, HERE)

from fire_compiler import AssignStmt, CallExpr, SubscriptExpr  # noqa: E402
from fire_compiler import Parser, py_tokenize  # noqa: E402

RUN_TIMEOUT = 300
BUILD_TIMEOUT = 900

PROBE = '''from std.compile import compile_info
from std.sys.info import is_nvidia_gpu, is_amd_gpu
from max.gpu.host.info import A100


def zebra_kern():
    comptime assert not is_nvidia_gpu(), "zebra_kern is not supported on NVIDIA GPU"
    print("z")


def yy():
    comptime assert not is_nvidia_gpu(), "yy is not supported on NVIDIA GPU"
    print("y")


def amd_only_kern():
    comptime assert not is_amd_gpu(), "amd_only_kern is not supported on AMD GPU"
    print("amd")


def alpha_kern():
    comptime assert not is_nvidia_gpu(), "alpha_kern is not supported on NVIDIA GPU"
    print("a")


def main():
    print(compile_info[zebra_kern, emission_kind="llvm", target=A100.target]())
    print(compile_info[alpha_kern, emission_kind="llvm", target=A100.target]())
    print(compile_info[yy, emission_kind="llvm", target=A100.target]())
    print(compile_info[amd_only_kern, emission_kind="llvm", target=A100.target]())
'''

HOST_PROBE = '''from std.compile import compile_info
from std.sys.info import is_nvidia_gpu


def alpha_kern():
    comptime assert not is_nvidia_gpu(), "alpha_kern is not supported on NVIDIA GPU"
    print("a")


def main():
    print(compile_info[alpha_kern, emission_kind="llvm"]())
'''

REFUSALS = [
    "constraint failed: alpha_kern is not supported on NVIDIA GPU",
    "constraint failed: yy is not supported on NVIDIA GPU",
    "constraint failed: zebra_kern is not supported on NVIDIA GPU",
]


def _run(args, timeout):
    cmd = [sys.executable, MEMSLOT, '--gb', '8', '--label', 'part2-' + args[0],
           '--', sys.executable, FIRE] + args
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


class TestNvidiaCompileInfoPart2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix='nvidia-part2-', dir=os.environ.get('TMPDIR'))
        cls.probe = os.path.join(cls.tmp, 'probe.mojo')
        cls.host_probe = os.path.join(cls.tmp, 'host_probe.mojo')
        with open(cls.probe, 'w') as f:
            f.write(PROBE)
        with open(cls.host_probe, 'w') as f:
            f.write(HOST_PROBE)

    def _assert_refusals_in_order(self, r, label):
        self.assertNotEqual(r.returncode, 0, f"{label} must exit non-zero:\n{r.stdout}\n{r.stderr}")
        self.assertNotIn("Traceback", r.stderr, f"{label} leaked a Python traceback:\n{r.stderr}")
        lines = [ln for ln in r.stderr.splitlines() if "constraint failed:" in ln]
        positions = []
        for want in REFUSALS:
            hits = [i for i, ln in enumerate(lines) if want in ln]
            self.assertEqual(len(hits), 1, f"{label}: expected one '{want}', got:\n{r.stderr}")
            positions.append(hits[0])
        self.assertEqual(positions, sorted(positions),
                         f"{label}: refusals must come in mangled-name order:\n{r.stderr}")
        self.assertEqual(len(lines), len(REFUSALS),
                         f"{label}: only the false asserts may be refused:\n{r.stderr}")

    def test_parser_keeps_target_keyword_after_positional_kernel(self):
        src = "x = compile_info[k, emission_kind=\"llvm\", target=A100.target]()\n"
        stmts = Parser(py_tokenize(src)).parse_module()
        call = stmts[0].value
        self.assertIsInstance(call, CallExpr)
        sub = call.func
        self.assertIsInstance(sub, SubscriptExpr)
        self.assertEqual(sub.kw_names, [None, 'emission_kind', 'target'])
        # The positional values stay where every consumer reads them.
        self.assertEqual(len(sub.index.elements), 3)
        self.assertIsNone(sub.attrs)

    def test_compiled_prepass_refuses_nvidia_target_in_mangled_order(self):
        # The compiled path's pre-pass, in-process: the same refusals, the same
        # order, with no static gate in front of it.
        from mojo.backend_gimple import device_select
        stmts = Parser(py_tokenize(PROBE)).with_filename('probe.mojo').parse_module()
        with self.assertRaises(RuntimeError) as cm:
            device_select.validate_nvidia_compile_info(stmts)
        lines = str(cm.exception).splitlines()
        self.assertEqual(lines, REFUSALS)
        # A module with no NVIDIA target request is a no-op.
        host = Parser(py_tokenize(HOST_PROBE)).with_filename('host.mojo').parse_module()
        device_select.validate_nvidia_compile_info(host)

    def test_nvidia_compile_info_kernels_names_the_targets_kernels(self):
        # Round 11: the same set the refusals evaluate, good kernels
        # included -- the `--emit asm` cross-compile routes exactly these
        # to PTX (`test_gpu_offload_validation_nvidia_part4.py`). A
        # `compile_info` with no `target=` names none of them.
        from mojo.middle.compile_info_target import nvidia_compile_info_kernels
        probe = Parser(py_tokenize(PROBE)).with_filename('probe.mojo').parse_module()
        # `amd_only_kern` is named with the same A100 target (its assert
        # is true for NVIDIA, so it draws no refusal above, but it is in
        # the set an NVIDIA cross-compile would emit).
        self.assertEqual(nvidia_compile_info_kernels(probe),
                         {'alpha_kern', 'amd_only_kern', 'yy', 'zebra_kern'})
        host = Parser(py_tokenize(HOST_PROBE)).with_filename('host.mojo').parse_module()
        self.assertEqual(nvidia_compile_info_kernels(host), set())

    def test_interpreter_refuses_nvidia_target_in_mangled_order(self):
        r = _run(['run', self.probe], RUN_TIMEOUT)
        self._assert_refusals_in_order(r, 'interpreter')

    def test_compiled_path_refuses_nvidia_target_in_mangled_order(self):
        out = os.path.join(self.tmp, 'probe_bin')
        r = _run(['build', '-o', out, self.probe], BUILD_TIMEOUT)
        self._assert_refusals_in_order(r, 'compiled')

    def test_host_compile_info_without_target_is_not_refused(self):
        r = _run(['run', self.host_probe], RUN_TIMEOUT)
        self.assertEqual(r.returncode, 0, f"host probe must run:\n{r.stdout}\n{r.stderr}")
        self.assertNotIn("constraint failed", r.stderr)
        # memslot/memcap report on stdout too; the probe's own line is `0`.
        self.assertIn('0', r.stdout.splitlines())


if __name__ == '__main__':
    unittest.main()
