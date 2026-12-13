"""Pins the GPU offload validation triage (part 1).

Part 1 was a documentation-only triage of the 10 Modular cases in
`bugs/hard/GPU_offload_validation_modular.md`.  Its doc was deleted when the
matrix was folded into that parent (`## Triage (part 1)`), which is now where
the live parts (5-7) are told to look.  This test keeps the matrix from rotting
and pins the two classifications that are checkable from the tree:

- the `max.gpu`-import cases (bundle order, both enqueue/device-passable
  closures, the end-to-end thunk) were blocked on module names this tree did
  not resolve; part 3a canonicalises `max.gpu.host` to `std.gpu.host` at the
  PARSER (`module_aliases.py`), so the import now resolves on both paths —
  the interpreter's Python shim and the compiled backend's in-tree host shim
  (`runtime/host_shims/std_gpu_host.mojo`), pinned by
  `test_max_gpu_host_import_resolves_to_device_context`,
  `test_compiled_path_resolves_max_gpu_host` and (for the plain
  `import max.gpu.host as mgh` spelling)
  `test_compiled_path_plain_import_max_gpu_host`;
- `simd_bad_size_lowering` is addressed: part 4's interpreter guard rejects
  widths 0/-1/3, and the compiled path now rejects them too (shared rule in
  `mojo/middle/simd_width.py`, pinned by `test_regress_gpu_offload_validation_modular_part4.py`).
- The two triage rows reconciled on 2026-12-13 against the landed
  NVIDIA-side fixes, pinned in-process here (no build, so no reservation):
  `compile_offload_bundle_order`'s diagnostic half -- the compiled
  pre-pass (`device_select.validate_nvidia_compile_info`) refuses the
  false comptime asserts in mangled-name order; and `sanitize_address`'s
  typed-alloc spelling -- the parser preserves `{length = N}` on
  `DictExpr.struct_fields` (pairs stays empty) instead of discarding it,
  which is what the compiled heap-buffer lowering reads. The full
  both-paths pins live in `test_gpu_offload_validation_nvidia_part2.py`
  and `test_gpu_offload_validation_nvidia_part6.py`.

If the parent doc is deleted because parts 5-7 have landed, this test should be
deleted with it: what it pins is the triage record, not a compiler behaviour
that outlives the record.

Quick test: this file only.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from exec_budget import BUILD_TIMEOUT, run_captured

# CPU budget for this file's runs (`fire.py run` and the compiled probe). Measured
# 2026-12-11 on HEAD: the worst healthy run is `fire.py run` of a 6-line program
# at 0.179 s CPU, so 20 s is about 100x it. The global RUN_CPU_BUDGET_S (10 s)
# is not raised; this file alone is sized.
RUN_CPU_S = 20


ROOT = Path(__file__).resolve().parent
PARENT = ROOT / "bugs" / "hard" / "GPU_offload_validation_modular.md"

CASES = [
    "compile_offload_unbound_param_error.mojo",
    "compile_offload_missing_symbol_error.mojo",
    "compile_offload_bundle_order.mojo",
    "enqueue_function_device_passable_closure_arg_error.mojo",
    "enqueue_function_device_passable_closure_arg_layout_error.mojo",
    "sanitize_address.mojo",
    "sanitize_address_inlined.mojo",
    "op_with_unsupported_type_error.mojo",
    "end_to_end_thunk_with_direct_compile.mojo",
    "simd_bad_size_lowering.mojo",
]

FOLLOW_UPS = ("part2", "part3", "part4", "out-of-scope")


def _triage_section() -> list[str]:
    lines = PARENT.read_text(encoding="utf-8").splitlines()
    start = next(
        (i for i, line in enumerate(lines) if line.startswith("## Triage (part 1")),
        None,
    )
    if start is None:
        return []
    section = []
    for line in lines[start:]:
        if section and line.startswith("## "):
            break
        section.append(line)
    return section


class TestGpuOffloadValidationPart1(unittest.TestCase):
    def test_parent_doc_holds_one_triage_row_per_case(self):
        section = _triage_section()
        self.assertTrue(
            section,
            msg=f"{PARENT} has no '## Triage (part 1' section; the part-1 "
            "matrix is where parts 2 and 3 are told to look",
        )
        rows = [line for line in section if line.startswith("| `")]
        self.assertEqual(
            len(rows), len(CASES), msg=f"expected {len(CASES)} triage rows, got {len(rows)}"
        )
        for case in CASES:
            with self.subTest(case=case):
                matches = [row for row in rows if f"`{case}`" in row]
                self.assertEqual(
                    len(matches), 1, msg=f"expected exactly one triage row for {case}"
                )
                self.assertTrue(
                    any(follow in matches[0] for follow in FOLLOW_UPS),
                    msg=f"{case} row has no part2/part3/part4/out-of-scope follow-up: {matches[0]}",
                )

    def test_max_gpu_host_import_resolves_to_device_context(self):
        # Part 3a: `max.gpu.host` is a thin alias of the interpreter's
        # std.gpu.host shim, so the Modular cases' import now resolves.
        (ROOT / ".tmp").mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", suffix=".mojo", delete=False, dir=ROOT / ".tmp"
        ) as f:
            f.write(
                "from max.gpu.host import DeviceContext, DeviceBuffer, GPUInfo\n"
                "\n"
                "\n"
                "def main():\n"
                "    ctx = DeviceContext()\n"
                "    info = GPUInfo.from_name['sm_90']()\n"
                "    print('ok')\n"
            )
            path = Path(f.name)
        try:
            # No inner memslot reservation: this child only INTERPRETS a
            # 6-line program (measured 0.0 GB peak), and a reservation's
            # admission queue on a busy machine is charged to this child's
            # own timeout — on 2026-12-08 an 8 GB request queued 90 s behind
            # other lanes and the test timed out with the program never
            # having started. The compiled build below does reserve.
            r = run_captured(
                [
                    sys.executable,
                    "fire.py",
                    "run",
                    str(path),
                ],
                cwd=ROOT,
                cpu_s=RUN_CPU_S,
            )
        finally:
            path.unlink(missing_ok=True)
        self.assertEqual(
            r.returncode,
            0,
            msg=f"max.gpu.host import should resolve\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        self.assertIn("ok", r.stdout)

    def _build_and_run_compiled(self, source: str, stem: str):
        """`fire.py build` + run the binary rather than the bare `fire.py <file>`
        form, because the bare form falls back to the interpreter when the
        compile fails — a diagnostic from the interpreter would make this pass
        without the compiled backend ever resolving the import."""
        (ROOT / ".tmp").mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", suffix=".mojo", delete=False, dir=ROOT / ".tmp"
        ) as f:
            f.write(source)
            path = Path(f.name)
        binary = ROOT / ".tmp" / stem
        binary.unlink(missing_ok=True)
        try:
            built = subprocess.run(
                [
                    sys.executable,
                    "tools/memslot.py",
                    "--gb",
                    "8",
                    "--label",
                    stem,
                    "--",
                    sys.executable,
                    "fire.py",
                    "build",
                    "-o",
                    str(binary),
                    str(path),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=BUILD_TIMEOUT,
            )
            self.assertEqual(
                built.returncode,
                0,
                msg="compiled backend must build the probe\n"
                f"stdout:\n{built.stdout}\nstderr:\n{built.stderr}",
            )
            ran = run_captured(
                [str(binary)], cwd=ROOT, cpu_s=RUN_CPU_S,
            )
        finally:
            path.unlink(missing_ok=True)
            binary.unlink(missing_ok=True)
        return ran

    def test_compiled_path_resolves_max_gpu_host(self):
        """Acceptance bullet 3: the same import on the COMPILED path."""
        # The doc's compiled-path probe, plus a non-default field and the
        # shim's own `name()`, so the imported DeviceContext is not merely
        # constructible: the compiled definition — field store AND method —
        # is what must be running (a stub answer would print `0`).
        ran = self._build_and_run_compiled(
            "from max.gpu.host import DeviceContext\n"
            "\n"
            "\n"
            "def main():\n"
            "    ctx = DeviceContext(3)\n"
            "    print('id', ctx.device_id)\n"
            "    print('name', ctx.name())\n",
            "gpu-part3a-max-compiled",
        )
        self.assertEqual(
            ran.returncode,
            0,
            msg=f"compiled max.gpu.host probe failed\nstdout:\n{ran.stdout}\nstderr:\n{ran.stderr}",
        )
        self.assertIn("id 3", ran.stdout)
        self.assertIn("name CPU (simulated, no GPU backend)", ran.stdout)

    def test_compiled_path_plain_import_max_gpu_host(self):
        """`import max.gpu.host as mgh` + `mgh.DeviceContext(7)` on the
        COMPILED path.

        The from-import spelling above inlines the shim; the plain-import
        spelling must too — a host shim is in-tree source, not a stdlib
        dylib member, so the stdlib/test-path skip in
        `_inline_bare_import_struct` must not turn it away. Before the fix
        this built cleanly and then refused at run time with
        `NotImplementedError: std.gpu.host.DeviceContext: module
        'std.gpu.host' is not compiled into this binary`.
        """
        ran = self._build_and_run_compiled(
            "import max.gpu.host as mgh\n"
            "\n"
            "\n"
            "def main():\n"
            "    ctx = mgh.DeviceContext(7)\n"
            "    print('id', ctx.device_id)\n"
            "    print('name', ctx.name())\n",
            "gpu-plain-import-max-compiled",
        )
        self.assertEqual(
            ran.returncode,
            0,
            msg=f"compiled plain-import max.gpu.host probe failed\n"
            f"stdout:\n{ran.stdout}\nstderr:\n{ran.stderr}",
        )
        self.assertIn("id 7", ran.stdout)
        self.assertIn("name CPU (simulated, no GPU backend)", ran.stdout)

    def test_typed_alloc_struct_fields_preserved_by_parser(self):
        # `sanitize_address.mojo`'s spelling: `alloc[Int]({length = N})`.
        # The fields must survive parsing on `struct_fields` with `pairs`
        # empty (every `pairs` consumer keeps its behaviour), while a
        # plain dict literal still lands in `pairs` with no fields. The
        # compiled heap lowering that reads the length is pinned by
        # test_gpu_offload_validation_nvidia_part6.py's typed-spelling
        # tests; this pins the parser half in-process.
        from fire_compiler import DictExpr, Parser, py_tokenize

        import dataclasses

        def find_dict(node):
            if isinstance(node, DictExpr):
                return node
            if dataclasses.is_dataclass(node):
                for f in dataclasses.fields(node):
                    v = getattr(node, f.name, None)
                    if isinstance(v, (str, int, float, bool, type(None))):
                        continue
                    hit = find_dict(v)
                    if hit is not None:
                        return hit
            if isinstance(node, (list, tuple)):
                for v in node:
                    hit = find_dict(v)
                    if hit is not None:
                        return hit
            return None

        typed = find_dict(
            Parser(py_tokenize("var p = alloc[Int]({length = 2}).unsafe_leak()\n"))
            .parse_module()[0]
        )
        self.assertIsNotNone(typed)
        self.assertEqual(typed.pairs, [])
        self.assertEqual([name for name, _ in typed.struct_fields], ["length"])
        self.assertEqual(typed.struct_fields[0][1].value, 2)

        plain = find_dict(
            Parser(py_tokenize("var d = {1: 2}\n")).parse_module()[0]
        )
        self.assertIsNotNone(plain)
        self.assertEqual(len(plain.pairs), 1)
        self.assertEqual(plain.struct_fields, [])

    def test_bundle_order_prepass_refuses_in_mangled_order_in_process(self):
        # `compile_offload_bundle_order.mojo`'s diagnostic half, on the
        # compiled path's pre-pass, in-process: kernels declared in
        # shuffled source order are refused in mangled-name order, and
        # the kernel whose assert is true for NVIDIA is not refused.
        # The both-paths (interpreter + build) pin is
        # test_gpu_offload_validation_nvidia_part2.py.
        from fire_compiler import Parser, py_tokenize

        from mojo.backend_gimple import device_select

        probe = (
            "from std.compile import compile_info\n"
            "from std.sys.info import is_nvidia_gpu, is_amd_gpu\n"
            "from max.gpu.host.info import A100\n"
            "\n\n"
            "def zebra_kern():\n"
            "    comptime assert not is_nvidia_gpu(), \"zebra_kern is not supported on NVIDIA GPU\"\n"
            "\n\n"
            "def yy():\n"
            "    comptime assert not is_nvidia_gpu(), \"yy is not supported on NVIDIA GPU\"\n"
            "\n\n"
            "def amd_only_kern():\n"
            "    comptime assert not is_amd_gpu(), \"amd_only_kern is not supported on AMD GPU\"\n"
            "\n\n"
            "def alpha_kern():\n"
            "    comptime assert not is_nvidia_gpu(), \"alpha_kern is not supported on NVIDIA GPU\"\n"
            "\n\n"
            "def main():\n"
            "    print(compile_info[zebra_kern, emission_kind=\"llvm\", target=A100.target]())\n"
            "    print(compile_info[alpha_kern, emission_kind=\"llvm\", target=A100.target]())\n"
            "    print(compile_info[yy, emission_kind=\"llvm\", target=A100.target]())\n"
            "    print(compile_info[amd_only_kern, emission_kind=\"llvm\", target=A100.target]())\n"
        )
        stmts = Parser(py_tokenize(probe)).with_filename("probe.mojo").parse_module()
        with self.assertRaises(RuntimeError) as cm:
            device_select.validate_nvidia_compile_info(stmts)
        self.assertEqual(
            str(cm.exception).splitlines(),
            [
                "constraint failed: alpha_kern is not supported on NVIDIA GPU",
                "constraint failed: yy is not supported on NVIDIA GPU",
                "constraint failed: zebra_kern is not supported on NVIDIA GPU",
            ],
        )

    def test_interpreter_simd_width_guard_is_intact(self):
        import myinterpreter

        valid = (1, 2, 4, 32768)
        invalid = (0, -1, 3, 5, 32769, 65536)
        for width in valid:
            with self.subTest(width=width):
                self.assertTrue(myinterpreter._mojo_simd_width_is_valid(width))
        for width in invalid:
            with self.subTest(width=width):
                self.assertFalse(myinterpreter._mojo_simd_width_is_valid(width))


if __name__ == "__main__":
    unittest.main()
