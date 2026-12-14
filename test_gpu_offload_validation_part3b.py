"""Pinning regression for GPU offload validation part 3b:
`DevicePassable` / `DeviceTypeEncoder` device encoding & layout support.

Part 3b (the GPU offload validation part-3b bug doc, deleted with this fix)
required, on the interpreter path:
- `DevicePassable` exists as a trait usable in `struct S(DevicePassable):`;
- `DeviceTypeEncoder` can compute a passable type's DEVICE encoding size
  (its declared `DeviceType` when it has one, else its host layout) and its
  HOST layout size, so the two can be compared (the comparison the
  `enqueue_function_device_passable_closure_arg_layout_error.mojo` case
  needs in part 3c);
- both are importable from `max.gpu.host` (the part-3a alias, interpreter
  half) and from `std.gpu.host`, as the SAME objects.

The sizes are this interpreter's layout model (see
`myinterpreter._mojo_host_layout_size`): scalars at their byte size,
pointers one word, SIMD `dtype * lanes`, struct fields in declaration
order each aligned up to its own alignment (capped at one word), the
struct rounded up to its largest field alignment.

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
from exec_budget import run_captured  # noqa: E402
RUN_INTERP_CPU_S = 20  # `fire.py run` interpreter child: ~100x its measured ~0.2 s CPU (exec_budget precedent)

# The doc's Done-when program, plus the size queries its Follow-up names.
DONE_WHEN_SRC = """\
from max.gpu.host import DeviceContext, DevicePassable, DeviceTypeEncoder


struct Pair(DevicePassable):
    var a: Int
    var b: Int

    comptime DeviceType = SIMD[DType.float32, 4]

    def __init__(out self, a: Int, b: Int):
        self.a = a
        self.b = b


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


struct Plain(DevicePassable):
    var a: Int
    var b: Int

    def __init__(out self):
        self.a = 0
        self.b = 0


def main():
    # `.name`, not the trait object itself: a MojoClass's repr is the
    # address-bearing default object repr tree-wide (see test_mro.py).
    print('DevicePassable:', DevicePassable.name)
    print('DeviceTypeEncoder:', DeviceTypeEncoder)
    print('pair device:', DeviceTypeEncoder.size_of[Pair]())
    print('pair host:', DeviceTypeEncoder.host_layout_size[Pair]())
    print('wide device:', DeviceTypeEncoder.size_of[Wide]())
    print('wide host:', DeviceTypeEncoder.host_layout_size[Wide]())
    print('plain device:', DeviceTypeEncoder.size_of[Plain]())
    print('plain host:', DeviceTypeEncoder.host_layout_size[Plain]())
    print('int device:', DeviceTypeEncoder.size_of[Int]())
    print('float32 device:', DeviceTypeEncoder.size_of[Float32]())
    print('simd device:', DeviceTypeEncoder.size_of[SIMD[DType.float32, 4]]())
    print('pair passable:', DeviceTypeEncoder.is_device_passable[Pair]())
    print('int passable:', DeviceTypeEncoder.is_device_passable[Int]())
    print('ok')
"""

EXPECTED_LINES = [
    "DevicePassable: DevicePassable",
    "DeviceTypeEncoder: DeviceTypeEncoder",
    "pair device: 16",
    "pair host: 16",
    "wide device: 16",
    "wide host: 32",
    "plain device: 16",
    "plain host: 16",
    "int device: 8",
    "float32 device: 4",
    "simd device: 16",
    "pair passable: True",
    "int passable: True",
    "ok",
]


def _run_interpreter(src):
    """Execute `src` through the interpreter the way `fire.py run` does
    (module statements, then the `main()` entry point) and return stdout."""
    from fire_compiler import Parser, py_tokenize
    from myinterpreter import Interpreter

    interpreter = Interpreter(filename="<test>", argv=["<test>"])
    for stmt in Parser(py_tokenize(src)).with_filename("<test>").parse_module():
        interpreter.execute(stmt)
    from fire_compiler import CallExpr, IdentExpr

    interpreter.eval_expr(CallExpr(func=IdentExpr(name="main"), args=[]))
    return interpreter


class TestDevicePassablePart3b(unittest.TestCase):
    def test_done_when_program(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _run_interpreter(DONE_WHEN_SRC)
        self.assertEqual(out.getvalue().splitlines(), EXPECTED_LINES)

    def test_done_when_via_fire_run(self):
        # The user-facing entry point (`fire.py run`): same program, through
        # the subprocess + memory reservation the other GPU tests use.
        (ROOT / ".tmp").mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", suffix=".mojo", delete=False, dir=ROOT / ".tmp"
        ) as f:
            f.write(DONE_WHEN_SRC)
            path = Path(f.name)
        try:
            r = run_captured(
                [
                    sys.executable,
                    "tools/memslot.py",
                    "--gb",
                    "8",
                    "--label",
                    "gpu-part3b-donewhen",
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
        self.assertEqual(
            r.returncode,
            0,
            msg=f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        # memslot's own banner/verdict lines share stdout; the program's
        # lines are everything else, in order.
        lines = [line for line in r.stdout.splitlines() if not line.startswith("memcap:")]
        self.assertEqual(lines, EXPECTED_LINES)

    def test_std_and_max_are_the_same_objects(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _run_interpreter(
                """\
from std.gpu.host import DevicePassable as StdPassable
from std.gpu.host import DeviceTypeEncoder as StdEncoder
from max.gpu.host import DevicePassable as MaxPassable
from max.gpu.host import DeviceTypeEncoder as MaxEncoder


def main():
    print(StdPassable is MaxPassable)
    print(StdEncoder is MaxEncoder)
"""
            )
        self.assertEqual(out.getvalue().splitlines(), ["True", "True"])

    def test_layout_model_and_refusals(self):
        # Direct queries against the objects the Mojo program sees, for the
        # layout rules the printed program above does not exercise.
        interpreter = _run_interpreter(
            """\
from max.gpu.host import DevicePassable, DeviceTypeEncoder


struct Mixed(DevicePassable):
    var flag: Bool
    var n: Int
    var f: Float32

    def __init__(out self):
        self.flag = True
        self.n = 0
        self.f = 0.0


struct Vec(DevicePassable):
    var v: SIMD[DType.float32, 4]
    var n: Int

    def __init__(out self):
        self.v = SIMD[DType.float32, 4](0.0)
        self.n = 0


struct Pair(DevicePassable):
    var a: Int
    var b: Int

    def __init__(out self):
        self.a = 0
        self.b = 0


struct Outer(DevicePassable):
    var inner: Pair
    var n: Int

    def __init__(out self):
        self.inner = Pair()
        self.n = 0


struct Child(Outer):
    pass


struct NotPassable:
    var a: Int

    def __init__(out self):
        self.a = 0


def main():
    pass
"""
        )
        encoder = interpreter.scope.get("DeviceTypeEncoder")
        mixed = interpreter.scope.get("Mixed")
        vec = interpreter.scope.get("Vec")
        outer = interpreter.scope.get("Outer")
        child = interpreter.scope.get("Child")
        not_passable = interpreter.scope.get("NotPassable")

        # flag@0 (1 byte), padding, n@8 (8), f@16 (4), end 20 -> round to
        # the struct alignment (8) = 24.
        self.assertEqual(encoder.host_layout_size(mixed), 24)
        # No DeviceType declared: device encoding is the identity.
        self.assertEqual(encoder.size_of(mixed), 24)
        # SIMD field (16 bytes) then an Int: 16 + 8 = 24, no padding.
        self.assertEqual(encoder.host_layout_size(vec), 24)
        # A nested passable struct field contributes its own host layout.
        self.assertEqual(encoder.host_layout_size(outer), 24)
        # Conformance is inherited through an intermediate struct.
        self.assertTrue(encoder.is_device_passable(child))
        self.assertEqual(encoder.size_of(child), 24)
        # A struct that never declared the trait is not passable, and asking
        # for its device encoding size is a loud refusal, not a guess.
        self.assertFalse(encoder.is_device_passable(not_passable))
        with self.assertRaises(TypeError) as cm:
            encoder.size_of(not_passable)
        self.assertIn("NotPassable", str(cm.exception))
        self.assertIn("DevicePassable", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
