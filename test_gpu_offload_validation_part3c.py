"""Pinning regression for GPU offload validation part 3c:
`compile_function` / `enqueue_function` argument validation.

Part 3b (landed here as the prerequisite, pinned by
`test_gpu_offload_validation_part3b.py`) made a `DevicePassable`'s device
encoding size and host layout size queryable. Part 3c is the elaboration-time
check the two Modular cases exercise -- both are host-side, so no GPU backend
is involved:

- `enqueue_function_device_passable_closure_arg_error.mojo`: an argument
  whose device encoding is not the declared parameter type must be refused
  with `constraint failed: argument #N ... is not encodable as the declared
  function argument type ...`.
- `enqueue_function_device_passable_closure_arg_layout_error.mojo`: a
  `DevicePassable` argument whose device encoding size differs from its host
  layout size must be refused with `constraint failed: ... encodes to N bytes
  but ... is M bytes`, carrying a `host_args=` hint.

Both run when the enqueue expression is evaluated, before the launch loop
(that is the interpreter's elaboration point). The checks are conservative:
an unannotated parameter or a value this interpreter cannot model is skipped,
which is what keeps a `DeviceBuffer` accepted for an `UnsafePointer`
parameter (its device encoding IS a pointer) and an `Int` argument accepted
for an `Int64` parameter.

Quick test: this file only.
"""

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
from exec_budget import COMPILE_TIMEOUT_S, run_captured  # noqa: E402
RUN_INTERP_CPU_S = 20  # `fire.py run` interpreter child: ~100x its measured ~0.2 s CPU (exec_budget precedent)

TYPE_MISMATCH_SRC = """\
from max.gpu.host import DeviceContext


def int_kernel(capture: Int):
    print(capture)


def main():
    var ctx = DeviceContext()
    ctx.enqueue_function[int_kernel](Float32(1.5), grid_dim=1, block_dim=1)
"""

LAYOUT_MISMATCH_SRC = """\
from max.gpu.host import DeviceContext, DevicePassable


struct Wide(DevicePassable):
    var a: Int
    var b: Int
    var c: Int
    var d: Int

    comptime DeviceType = SIMD[DType.float32, 4]

    def __init__(out self):
        self.a = 0
        self.b = 0
        self.c = 0
        self.d = 0


def wide_kernel(capture: Wide):
    pass


def main():
    var ctx = DeviceContext()
    ctx.enqueue_function[wide_kernel](Wide(), grid_dim=1, block_dim=1)
"""

MATCHING_SRC = """\
from max.gpu.host import DeviceContext


def add_one(x: Int):
    print(x + 1)


def main():
    var ctx = DeviceContext()
    ctx.enqueue_function[add_one](41, grid_dim=1, block_dim=1)
"""

NARROW_SCALAR_SRC = """\
from max.gpu.host import DeviceContext


def narrow_kernel(x: Int8, y: Int16):
    print(Int(x) + Int(y))


def main():
    var ctx = DeviceContext()
    ctx.enqueue_function[narrow_kernel](Int8(5), Int16(6), grid_dim=1, block_dim=1)
"""

DEVICE_BUFFER_SRC = """\
from max.gpu.host import DeviceContext


def fill(buf: UnsafePointer[Float32, MutAnyOrigin], n: Int):
    buf[0] = 1.0


def main():
    var ctx = DeviceContext()
    var buf = ctx.enqueue_create_buffer[DType.float32](4)
    ctx.enqueue_function[fill](buf, 4, grid_dim=1, block_dim=1)
    print("ok")
"""

STRUCT_TYPE_MISMATCH_SRC = """\
from max.gpu.host import DeviceContext, DevicePassable


struct Pair(DevicePassable):
    var a: Int
    var b: Int

    def __init__(out self):
        self.a = 0
        self.b = 0


struct Plain(DevicePassable):
    var a: Int
    var b: Int

    def __init__(out self):
        self.a = 0
        self.b = 0


def pair_kernel(capture: Pair):
    pass


def main():
    var ctx = DeviceContext()
    ctx.enqueue_function[pair_kernel](Plain(), grid_dim=1, block_dim=1)
"""


def _run_interpreter(src):
    """Execute `src` through the interpreter the way `fire.py run` does
    (module statements, then the `main()` entry point)."""
    from fire_compiler import CallExpr, IdentExpr, Parser, py_tokenize
    from myinterpreter import Interpreter

    interpreter = Interpreter(filename="<test>", argv=["<test>"])
    for stmt in Parser(py_tokenize(src)).with_filename("<test>").parse_module():
        interpreter.execute(stmt)
    interpreter.eval_expr(CallExpr(func=IdentExpr(name="main"), args=[]))
    return interpreter


def _run_fire_run(src, label):
    """The user-facing entry point, through the memory reservation every
    GPU test uses. Returns the completed process."""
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
            
            text=True,
            cpu_s=RUN_INTERP_CPU_S,
        )
    finally:
        path.unlink(missing_ok=True)


class TestEnqueueArgumentValidationPart3c(unittest.TestCase):
    def test_layout_mismatch_is_refused(self):
        with self.assertRaises(RuntimeError) as cm:
            _run_interpreter(LAYOUT_MISMATCH_SRC)
        text = str(cm.exception)
        self.assertIn('constraint failed: argument #0', text)
        # The Modular FileCheck shape: `encodes to 16 bytes but ... is
        # 32 bytes`, with the host argument list as the hint.
        self.assertIn('encodes to 16 bytes but', text)
        self.assertIn('is 32 bytes', text)
        self.assertIn('host_args=(', text)
        self.assertIn('Wide', text)

    def test_type_mismatch_is_refused(self):
        with self.assertRaises(RuntimeError) as cm:
            _run_interpreter(TYPE_MISMATCH_SRC)
        text = str(cm.exception)
        self.assertIn('constraint failed: argument #0', text)
        self.assertIn(
            'is not encodable as the declared function argument type', text)
        self.assertIn('Int', text)

    def test_struct_type_mismatch_is_refused(self):
        # Same size (16 bytes) and the same shape, different declared type:
        # the encoding is a TYPE, not just a byte count.
        with self.assertRaises(RuntimeError) as cm:
            _run_interpreter(STRUCT_TYPE_MISMATCH_SRC)
        text = str(cm.exception)
        self.assertIn(
            'is not encodable as the declared function argument type', text)
        self.assertIn('Pair', text)

    def test_matching_arguments_launch_normally(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _run_interpreter(MATCHING_SRC)
        self.assertEqual(out.getvalue().splitlines(), ["42"])

    def test_narrow_scalar_capture_is_not_refused(self):
        # This interpreter constructs `Int8(5)` as a plain Python int, so the
        # VALUE's width is not modelled; the check must compare the scalar
        # kind and leave an unknown width alone instead of inventing an
        # 8-byte Int that would refuse its own declared Int8 parameter.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _run_interpreter(NARROW_SCALAR_SRC)
        self.assertEqual(out.getvalue().splitlines(), ["11"])

    def test_device_buffer_is_encodable_as_unsafe_pointer(self):
        # A DeviceBuffer's device encoding is a pointer, so it satisfies an
        # `UnsafePointer` parameter; the check must not refuse it.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _run_interpreter(DEVICE_BUFFER_SRC)
        self.assertEqual(out.getvalue().splitlines(), ["ok"])

    def test_done_when_reproducer_via_fire_run(self):
        # The doc's named quick test: the interpreter path exits non-zero
        # with the type-compatibility diagnostic. Before the part-3c check
        # this program exits 0 (the kernel simply prints its Float32).
        r = _run_fire_run(TYPE_MISMATCH_SRC, "gpu-part3c-interp")
        self.assertNotEqual(
            r.returncode,
            0,
            msg=f"enqueue accepted a mismatched capture\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        self.assertIn(
            'is not encodable as the declared function argument type',
            r.stderr,
            msg=f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )

    def test_layout_mismatch_via_fire_run(self):
        r = _run_fire_run(LAYOUT_MISMATCH_SRC, "gpu-part3c-layout")
        self.assertNotEqual(
            r.returncode,
            0,
            msg=f"enqueue accepted a truncated capture\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        self.assertIn('encodes to 16 bytes but', r.stderr,
                      msg=f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}")
        self.assertIn('host_args=(', r.stderr)


def _run_fire_compile(src, label):
    """The compiled path (`fire.py <file>`), through the memory reservation
    every GPU test uses. Returns the completed process."""
    (ROOT / ".tmp").mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", suffix=".mojo", delete=False, dir=ROOT / ".tmp"
    ) as f:
        f.write(src)
        path = Path(f.name)
    try:
        return subprocess.run(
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
                str(path),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=COMPILE_TIMEOUT_S,
        )
    finally:
        path.unlink(missing_ok=True)


def _validate_compiled(src):
    """Run the compiled backend's enqueue-argument validation pass (the
    `device_select` pre-pass `gen_module_impl` runs before emission) over
    `src`'s AST, exactly as the compiled path reaches it."""
    from fire_compiler import Parser, py_tokenize
    import mojo.backend_gimple.device_select as dsel

    stmts = Parser(py_tokenize(src)).with_filename("<test>").parse_module()
    dsel.validate_enqueue_arguments(stmts)


class TestEnqueueValidationCompiledPath(unittest.TestCase):
    """The compiled half of part 3c: `fire.py <file>` must refuse the same
    two captures with the same diagnostics, before any module resolution
    can mask the real problem. Before the compiled pass existed the
    type-mismatch program exited 1 with `unable to locate module 'max'`."""

    def test_done_when_reproducer_via_compiled_path(self):
        # The doc's named compiled quick test.
        r = _run_fire_compile(TYPE_MISMATCH_SRC, "gpu-part3c-compiled")
        self.assertNotEqual(
            r.returncode,
            0,
            msg=f"compiled path accepted a mismatched capture\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        self.assertIn(
            'is not encodable as the declared function argument type',
            r.stderr,
            msg=f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        self.assertNotIn(
            'unable to locate module', r.stderr,
            msg=f"the enqueue check must be diagnosed, not masked by module "
                f"resolution\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )

    def test_layout_mismatch_via_compiled_path(self):
        r = _run_fire_compile(LAYOUT_MISMATCH_SRC, "gpu-part3c-compiled-layout")
        self.assertNotEqual(
            r.returncode,
            0,
            msg=f"compiled path accepted a truncated capture\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        self.assertIn('encodes to 16 bytes but', r.stderr,
                      msg=f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}")
        self.assertIn('host_args=(', r.stderr)

    def test_type_mismatch_via_compiled_build(self):
        # The build form has no interpreter fallback: the diagnostic and
        # the non-zero exit are the compiled backend's own (its pass
        # names the capture by its constructor spelling, `Float32`,
        # where the interpreter's value model would say `Float64`).
        (ROOT / ".tmp").mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", suffix=".mojo", delete=False, dir=ROOT / ".tmp"
        ) as f:
            f.write(TYPE_MISMATCH_SRC)
            path = Path(f.name)
        out_path = ROOT / ".tmp" / "gpu-part3c-built-prog"
        try:
            r = subprocess.run(
                [
                    sys.executable,
                    "tools/memslot.py",
                    "--gb",
                    "8",
                    "--label",
                    "gpu-part3c-build",
                    "--",
                    sys.executable,
                    "fire.py",
                    "build",
                    "-o",
                    str(out_path),
                    str(path),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=COMPILE_TIMEOUT_S,
            )
        finally:
            path.unlink(missing_ok=True)
            out_path.unlink(missing_ok=True)
        self.assertNotEqual(
            r.returncode,
            0,
            msg=f"compiled build accepted a mismatched capture\n"
                f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        self.assertIn(
            "constraint failed: argument #0 of 'int_kernel' of type "
            "'Float32' is not encodable as the declared function "
            "argument type 'Int'",
            r.stderr,
            msg=f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        self.assertFalse(out_path.exists())

    def test_struct_type_mismatch_via_compiled_path(self):
        r = _run_fire_compile(
            STRUCT_TYPE_MISMATCH_SRC, "gpu-part3c-compiled-struct")
        self.assertNotEqual(
            r.returncode,
            0,
            msg=f"compiled path accepted a mismatched struct capture\n"
                f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        self.assertIn(
            'is not encodable as the declared function argument type',
            r.stderr,
            msg=f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        self.assertIn('Pair', r.stderr,
                      msg=f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}")

    def test_compiled_validation_refuses_the_same_captures(self):
        # The pass itself, without a full compile: same diagnostics the
        # interpreter raises (the two engines ask one size model).
        with self.assertRaises(RuntimeError) as cm:
            _validate_compiled(TYPE_MISMATCH_SRC)
        self.assertIn(
            'is not encodable as the declared function argument type',
            str(cm.exception))
        with self.assertRaises(RuntimeError) as cm:
            _validate_compiled(LAYOUT_MISMATCH_SRC)
        self.assertIn('encodes to 16 bytes but', str(cm.exception))
        with self.assertRaises(RuntimeError) as cm:
            _validate_compiled(STRUCT_TYPE_MISMATCH_SRC)
        self.assertIn(
            'is not encodable as the declared function argument type',
            str(cm.exception))

    def test_compiled_validation_accepts_matching_arguments(self):
        # No raise: a matching scalar, narrow scalars spelled with their
        # constructor, and a DeviceBuffer flowing through a variable the
        # static pass cannot type (skipped, like the interpreter's
        # unmodelled values) all compile.
        _validate_compiled(MATCHING_SRC)
        _validate_compiled(NARROW_SCALAR_SRC)
        _validate_compiled(DEVICE_BUFFER_SRC)

    def test_compile_function_call_shape_is_not_an_enqueue(self):
        # `compile_function[k](...)` is the registrar that RETURNS a
        # compiled kernel; its call args are not enqueue captures (the
        # interpreter validates enqueue only, and
        # `test_metal_codegen.py`'s registrar shape calls
        # `compile_function[k](4, 1, 1)` against pointer parameters).
        # The compiled pass must not refuse that shape.
        _validate_compiled(
            "def k(out: UnsafePointer[Float32, MutAnyOrigin], len: Int):\n"
            "    out[0] = 1.0\n"
            "\n"
            "def main():\n"
            "    ctx = DeviceContext()\n"
            "    ctx.compile_function[k](4, 1, 1)\n"
        )


if __name__ == "__main__":
    unittest.main()
