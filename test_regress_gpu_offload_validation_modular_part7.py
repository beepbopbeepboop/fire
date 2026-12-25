"""Regression: `std.compile.compile_info` must refuse an unsliceable kernel.

Covers the `compile_offload_missing_symbol_error.mojo` case: a statically named
module-level kernel is accepted, while a computed kernel -- a runtime function
pointer (`get_fn[False]()`) or a parametrized reference (`get_fn[False]`) -- is
refused with `cannot slice out exported symbol`, not silently stubbed to 0.
Only the call form names the sliced symbol (`scale`); the parametrized
reference names the parameterized callee it mentions (`get_fn`).

The offload-compile API is spelled `std.compile` in the older stdlib and
`std.sys.compile` in the new-modular stdlib (with `compile_info` re-exported
from the package's `compile` submodule), so the same shim -- not the catch-all
`std.*` auto-stub whose values are all `0` -- must answer every spelling.

Quick test: this file only (a few interpreter runs, ~5 s, < 0.1 GB).
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from exec_budget import run_captured

# CPU budget for each `fire.py run`: 25 s, not the 10 s default. Measured
# 2026-12-11 on this file: each run (memslot-wrapped `fire.py run`, child CPU
# from RUSAGE_CHILDREN) used 0.24-0.25 s over three runs, so 25 s is about
# 100x the healthy worst case. The global RUN_CPU_BUDGET_S is not raised.
RUN_CPU_S = 25


ROOT = Path(__file__).resolve().parent

STATIC_KERNEL = '''from std.compile import compile_info


def scale(x: Int) -> Int:
    return x * 3


def main():
    compile_info[scale, emission_kind="llvm"]()
    print(3)
'''

RUNTIME_POINTER_KERNEL = '''from std.compile import compile_info


def scale(x: Int) -> Int:
    return x * 3


def get_fn[flag: Bool]():
    return scale


def main():
    compile_info[get_fn[False](), emission_kind="llvm"]()
    print(0)
'''

PARAMETRIZED_REFERENCE_KERNEL = '''from std.compile import compile_info


def scale(x: Int) -> Int:
    return x * 3


def get_fn[flag: Bool]():
    return scale


def main():
    compile_info[get_fn[False], emission_kind="llvm"]()
    print(0)
'''


ALIAS_MODULES = (
    "std.sys.compile",
    "std.sys.compile.compile",
    "std.compile.compile",
)

DOTTED_RUNTIME_POINTER_KERNEL = '''import std.sys.compile


def scale(x: Int) -> Int:
    return x * 3


def get_fn[flag: Bool]():
    return scale


def main():
    std.sys.compile.compile_info[get_fn[False](), emission_kind="llvm"]()
    print(0)
'''


def _with_module(src: str, module: str) -> str:
    """The probe with its `std.compile` import rewritten to `module`."""
    return src.replace("from std.compile import compile_info",
                       f"from {module} import compile_info", 1)


def _run(src: str, label: str) -> subprocess.CompletedProcess[str]:
    (ROOT / ".tmp").mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", suffix=".mojo", delete=False, dir=ROOT / ".tmp"
    ) as f:
        f.write(src)
        path = Path(f.name)
    try:
        return run_captured(
            [
                sys.executable,
                "tools/memslot.py",
                "--gb",
                "8",
                "--label",
                label,
                "--",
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


class TestCompileInfoExportedSymbol(unittest.TestCase):
    def _assert_refused(self, r: subprocess.CompletedProcess[str],
                        prefix: str = "", names: tuple[str, ...] = ()) -> None:
        combined = r.stdout + r.stderr
        where = f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}"
        self.assertNotEqual(
            r.returncode, 0, msg=f"{prefix}expected refusal\n{where}"
        )
        self.assertIn(
            "cannot slice out exported symbol",
            combined,
            msg=f"{prefix}missing the canonical diagnostic\n{where}",
        )
        for name in names:
            self.assertIn(
                name,
                combined,
                msg=f"{prefix}diagnostic does not name the symbol\n{where}",
            )
        self.assertNotIn(
            "Traceback (most recent call last)",
            combined,
            msg=f"{prefix}an internal traceback is not a diagnostic\n{where}",
        )

    def test_static_kernel_is_accepted(self) -> None:
        r = _run(STATIC_KERNEL, "gpu-part7-static")
        self.assertEqual(
            r.returncode, 0, msg=f"expected success\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}"
        )
        self.assertIn("3", r.stdout)

    def test_runtime_function_pointer_kernel_is_refused(self) -> None:
        r = _run(RUNTIME_POINTER_KERNEL, "gpu-part7-runtime")
        self._assert_refused(r, names=("scale",))

    def test_parametrized_reference_kernel_is_refused(self) -> None:
        # `get_fn[False]` (no call) is still a computed kernel: the bracket
        # names a specialization, not a symbol that can be sliced out.
        r = _run(PARAMETRIZED_REFERENCE_KERNEL, "gpu-part7-paramref")
        self._assert_refused(r)

    def test_alias_spellings_accept_a_static_kernel(self) -> None:
        # `std.sys.compile` (and its `compile` submodule) is the new-modular
        # spelling of the same module; it must reach the real shim, not the
        # catch-all `std.*` auto-stub.
        for module in ALIAS_MODULES:
            with self.subTest(module=module):
                r = _run(_with_module(STATIC_KERNEL, module),
                         "gpu-part7-alias-static")
                self.assertEqual(
                    r.returncode, 0,
                    msg=f"{module}: expected success\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}",
                )
                self.assertIn("3", r.stdout)

    def test_alias_spellings_refuse_a_runtime_pointer_kernel(self) -> None:
        for module in ALIAS_MODULES:
            with self.subTest(module=module):
                r = _run(_with_module(RUNTIME_POINTER_KERNEL, module),
                         "gpu-part7-alias-runtime")
                self._assert_refused(r, prefix=f"{module}: ", names=("scale",))

    def test_dotted_sys_compile_import_refuses_runtime_pointer_kernel(self) -> None:
        r = _run(DOTTED_RUNTIME_POINTER_KERNEL, "gpu-part7-dotted-sys-compile")
        self._assert_refused(r, names=("scale",))


if __name__ == "__main__":
    unittest.main()
