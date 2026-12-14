#!/usr/bin/env python3
"""NVIDIA PTX end-to-end acceptance (GPU offload validation, NVIDIA part 4).

The parent doc's "Done when" is a `--gpu-target nvidia` build of a Float32
kernel with a buffer and a scalar that launches on a CUDA machine and writes
the expected output. This file is the acceptance for it, in two halves:

1. Everywhere (no toolkit, no device needed). The C for the nvidia target is
   generated in-process by `gimple_codegen.compile_to_gimple`, and the
   embedded device sidecar is checked against the host launcher:
   * exactly one `.visible .entry shared_kernel_<hash>(` in the sidecar, and
     no other entry -- the entry's linkage name, not the source name;
   * its parameter list is the host marshalling order (buffers first, then
     scalars, declaration order) with the declared PTX types
     (`.param .u64` for a pointer, `.param .b32` for an `Int` scalar), and no
     index variable (`__gid`/`__bid`/`__lid`/`__grid`/`__block`) among them;
   * the `_mg_run("<linkage>", <n_bufs>, ..., <n_scalars>, ...)` call that
     dispatches it names that same linkage entry and carries the same
     counts.

   The PTX is embedded by `device_glue_nvidia.c_string_literal`, which chunks
   the text at 72 characters into ADJACENT C string literals. The literal
   boundaries are removed before matching, so a `.entry` parameter list that
   spans literals is matched whole.

2. On a CUDA machine only. The probe is built with `fire.py build
   --gpu-target nvidia` and run; the written-back buffer must equal the
   reference sums, the exit code must be 0, and `_mojo_gpu_dispatch_count()`
   must be greater than zero, so a silent CPU fallback cannot pass. This half
   is skipped, with the missing facts named, unless a CUDA toolkit (`nvcc`,
   `ptxas`, or `cuda.h` on an include path) AND a visible device
   (`nvidia-smi -L` succeeds) are both present.

Every subprocess that compiles goes through `tools/memslot.py --gb 8`. Half 1
is one in-process C generation (no compiler binary, no link); half 2 is one
`fire.py build` and one run.

Run: `python3 tools/memslot.py --gb 8 --label nvidia-ptx-e2e -- python3
test_gpu_offload_validation_nvidia_ptx_endtoend.py`
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from exec_budget import BUILD_TIMEOUT, BudgetExceeded, run_captured

ROOT = Path(__file__).resolve().parent

# One buffer-in, buffer-in, buffer-out, scalar kernel. Three elements, so the
# reference result is three sums and the dispatch is one launch.
PROBE_SRC = """\
@gpu
def vec_add(in0: UnsafePointer[Float32, MutAnyOrigin],
            in1: UnsafePointer[Float32, MutAnyOrigin],
            output: UnsafePointer[Float32, MutAnyOrigin], len: Int):
    if global_idx.x >= len:
        return
    output[global_idx.x] = in0[global_idx.x] + in1[global_idx.x]


def main():
    a = [0.0, 1.0, 2.0]
    b = [2.0, 2.0, 2.0]
    o = [-999.0, -999.0, -999.0]
    vec_add(a, b, o, 3)
    for v in o:
        print(v)
    print("d", _mojo_gpu_dispatch_count())
"""

REFERENCE = [2.0, 3.0, 4.0]  # a + b, element-wise

# The parameter list, in host marshalling order, with the declared PTX types.
EXPECTED_PARAMS = [
    ".param .u64 in0",
    ".param .u64 in1",
    ".param .u64 output",
    ".param .b32 len",
]
INDEX_VARIABLES = ("__gid", "__bid", "__lid", "__grid", "__block")

# Adjacent C string literals meet at a line break: `"...<end>"` newline
# `"<start>...`. The emitter never writes a real newline inside a literal (it
# escapes it), so this pattern only matches a literal boundary.
LITERAL_BOUNDARY = re.compile(r'"\s*\n\s*"')
ENTRY = re.compile(r"\.entry\s+(\w+)\(")
LAUNCH = re.compile(r'_mg_run\("(\w+)", (\d+), _mg_bufs, _mg_sizes, (\d+), _mg_scalars,')

GENERATE = (
    "import sys, gimple_codegen as g\n"
    "src = open(sys.argv[1]).read()\n"
    "c = g.compile_to_gimple(src, do_imports=True, filename=sys.argv[1],\n"
    "                        auto_gpu=False, gpu_target='nvidia')\n"
    "open(sys.argv[2], 'w').write(c)\n"
)


def _scratch() -> Path:
    scratch = ROOT / ".tmp"
    scratch.mkdir(exist_ok=True)
    return scratch


def _joined(c: str) -> str:
    """The generated C with the adjacent-literal boundaries removed."""
    return LITERAL_BOUNDARY.sub("", c)


def _memslot(label: str, argv: list[str]) -> subprocess.CompletedProcess:
    # Both children are compiles (the GENERATE codegen and a `fire.py build`),
    # so the budget is spelled by its compile NAME here rather than threaded
    # in as a `timeout` parameter: a parameter on a `[sys.executable, ...]`
    # argv is classified as a run site by `exec_budget.run_budget_sites`,
    # which is not what either child is. Both callers passed BUILD_TIMEOUT,
    # so this is value-identical.
    return subprocess.run(
        [sys.executable, "tools/memslot.py", "--gb", "8", "--label", label, "--", *argv],
        cwd=ROOT, capture_output=True, text=True, timeout=BUILD_TIMEOUT,
    )


def _toolkit_missing() -> list[str]:
    """Why the CUDA toolkit is not usable here; empty when it is present."""
    if shutil.which("nvcc") or shutil.which("ptxas"):
        return []
    roots = [os.environ.get("CUDA_PATH"), os.environ.get("CUDA_HOME"), "/usr/local/cuda"]
    roots += os.environ.get("CPATH", "").split(os.pathsep)
    for root in filter(None, roots):
        for header in (Path(root) / "include" / "cuda.h", Path(root) / "cuda.h"):
            if header.is_file():
                return []
    return ["no nvcc/ptxas on PATH and no cuda.h under CUDA_PATH, /usr/local/cuda or CPATH"]


def _device_missing() -> list[str]:
    """Why no CUDA device is visible here; empty when one is."""
    if shutil.which("nvidia-smi") is None:
        return ["nvidia-smi is not on PATH"]
    try:
        r = run_captured(["nvidia-smi", "-L"])
    except (OSError, BudgetExceeded) as e:
        return [f"nvidia-smi failed to run ({e})"]
    if r.returncode != 0 or "GPU" not in r.stdout:
        return [f"nvidia-smi reports no device (exit {r.returncode})"]
    return []


class NvidiaSidecarLauncherAgreementTest(unittest.TestCase):
    """Half 1: the sidecar and the host launcher agree, on any machine."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="nvptx-e2e-", dir=_scratch()))
        source = cls.tmp / "vec_add.mojo"
        source.write_text(PROBE_SRC)
        out = cls.tmp / "vec_add.c"
        r = _memslot("nvidia-ptx-e2e-gen", [sys.executable, "-c", GENERATE, str(source), str(out)])
        assert r.returncode == 0, r.stdout + r.stderr
        cls.c = out.read_text()

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_exactly_one_entry_for_the_kernel(self) -> None:
        entries = ENTRY.findall(_joined(self.c))
        self.assertEqual(len(entries), 1, msg="sidecar entries")
        self.assertRegex(entries[0], r"\Ashared_kernel_[0-9a-f]{8}\Z")

    def test_entry_parameters_are_host_order_with_declared_types(self) -> None:
        m = re.search(r"\.entry \w+\(([^)]*)\)", _joined(self.c))
        self.assertIsNotNone(m, msg="no `.entry <linkage>(` parameter list")
        params = [p.strip() for p in m.group(1).split(",")]
        self.assertEqual(params, EXPECTED_PARAMS)
        for index in INDEX_VARIABLES:
            self.assertFalse(any(index in p for p in params), msg=index)

    def test_launch_call_carries_matching_counts(self) -> None:
        m = LAUNCH.search(_joined(self.c))
        self.assertIsNotNone(m, msg="no `_mg_run(\"<linkage>\", ...)` launch call")
        # The dispatch name is the entry's linkage name: the emitter and
        # the host wrapper hash one launch contract through one function,
        # so the driver is asked for the entry that was emitted.
        self.assertEqual(m.group(1), ENTRY.findall(_joined(self.c))[0])
        n_bufs, n_scalars = int(m.group(2)), int(m.group(3))
        self.assertEqual(n_bufs, 3)
        self.assertEqual(n_scalars, 1)
        self.assertEqual(n_bufs + n_scalars, len(EXPECTED_PARAMS))


class NvidiaRunOnCudaMachineTest(unittest.TestCase):
    """Half 2: build and run on a CUDA machine; skipped everywhere else."""

    def test_built_binary_writes_the_reference_and_dispatches(self) -> None:
        missing = _toolkit_missing() + _device_missing()
        if missing:
            self.skipTest("CUDA run skipped: " + "; ".join(missing))

        tmp = Path(tempfile.mkdtemp(prefix="nvptx-e2e-run-", dir=_scratch()))
        try:
            source = tmp / "vec_add.mojo"
            source.write_text(PROBE_SRC)
            binary = tmp / "vec_add"
            r = _memslot("nvidia-ptx-e2e-build",
                         [sys.executable, "fire.py", "build", "--gpu-target", "nvidia",
                          "-o", str(binary), str(source)])
            self.assertEqual(r.returncode, 0, msg=(r.stdout + r.stderr)[-4000:])

            run = run_captured([str(binary)])
            self.assertEqual(run.returncode, 0, msg=run.stderr[-4000:])

            lines = run.stdout.strip().splitlines()
            values = [float(v) for v in lines[:3]]
            self.assertEqual(values, REFERENCE, msg=run.stdout)
            dispatch = [ln for ln in lines if ln.startswith("d ")]
            self.assertEqual(len(dispatch), 1, msg=run.stdout)
            self.assertGreater(int(dispatch[0].split()[1]), 0, msg=run.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
