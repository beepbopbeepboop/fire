"""NVIDIA part 5: one kernel offloaded directly and through a thunk is one `.entry`.

`end_to_end_thunk_with_direct_compile.mojo` offloads the same kernel two ways:
a direct `@gpu` compile and an `enqueue_function` thunk. The NVIDIA device
sidecar must hold exactly one `.visible .entry shared_kernel_<hash>` for it
-- one PTX definition, one launch wrapper, and the host dispatch string
agreeing with the entry's linkage name -- because Modular's requirement is
that the kernel is not duplicated in the offload bundle.

Three findings the acceptance pins, in the order they were measured:

* The probe did not build at all. Any translation unit holding a kernel-free
  module that is compiled BEFORE the kernel module -- and every GPU program
  imports `std.gpu.host`, which is kernel-free -- emitted the empty
  introspection entry points (`_mojo_gpu_kernel_count` and three siblings),
  and the kernel module's full sidecar then redefined them: "redefinition of
  '_mojo_gpu_kernel_count'" on the C compile. The fix is one definition per
  translation unit, finished by the outermost `gen_module` call
  (`module_gen.finish_translation_unit`).
* Once that builds, the direct+thunk probe must carry exactly one
  `.visible .entry shared_kernel_<hash>` (the duplication this doc names),
  the thunk-only control must carry one too, and the single `_mg_run(...)`
  dispatch name must be that entry's linkage name -- the name
  `cuModuleGetFunction` resolves -- not the kernel's source name.
* A kernel-free `--gpu-target nvidia` build and the host build of the same
  probe must still build and run, the host one on the CPU-simulated path.
* Interpreted, a kernel function value answers its source name for
  `__name__` (the spelling exact-file launch code reads), as do the
  wrapper values around one -- an alias, a `compile_function[kern]()`
  token, a bound method, an overload set, a comptime-bound function --
  and an explicit `f.__name__ = "..."` assignment stays authoritative
  over that default, while a non-function still refuses the read.
* The same values answer the declared source name for `__qualname__`
  and `None` for `__doc__`, by both the member spelling and the
  Python-level `getattr(value, attr)` spelling -- the compiled path's
  noted-word defaults (`__name__`/`__qualname__` the noted name,
  `__doc__` None). Before: the member `__qualname__` read refused on
  every representation, `__doc__` leaked the host wrapper class's own
  docstring, and `getattr(wrapper, "__name__")` missed on every
  wrapper value.

The generated C is read from `gimple_codegen.compile_to_gimple`, the same
translation unit `fire.py build` compiles (`fire.py` deletes its scratch `.ci`
when it finishes, so the text is taken in-process). The PTX sits there as the
sidecar's C string literal, so each `.entry` the sidecar holds is one
occurrence; the definitions of the four entry points are counted for the same
reason. A `--gpu-target nvidia` binary cannot be linked on a machine without
the CUDA toolkit (`runtime/fire_cuda.c` needs `cuda.h`), so the NVIDIA halves
stop at the generated text; the kernel-free nvidia build and the host build,
which do link here, are run end to end. Every subprocess goes through
`tools/memslot.py --gb 8`.

Quick test: this file only (two in-process compiles, two `fire.py build` runs).
"""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from exec_budget import BUILD_TIMEOUT, run_captured

ROOT = Path(__file__).resolve().parent

DIRECT_AND_THUNK_SRC = """\
from std.gpu.host import DeviceContext


@gpu
def kern(out: UnsafePointer[Float32, MutAnyOrigin], len: Int):
    out[0] = 1.0


def main():
    var ctx = DeviceContext()
    var buf = ctx.enqueue_create_buffer[DType.float32](1)
    ctx.enqueue_function[kern](buf, 1, grid_dim=1, block_dim=1)
    print("ran-host")
"""

# Reached only through the thunk: the registrar makes it a kernel.
THUNK_ONLY_SRC = """\
from std.gpu.host import DeviceContext


def kern(out: UnsafePointer[Float32, MutAnyOrigin], len: Int):
    out[0] = 1.0


def main():
    var ctx = DeviceContext()
    var buf = ctx.enqueue_create_buffer[DType.float32](1)
    ctx.enqueue_function[kern](buf, 1, grid_dim=1, block_dim=1)
    print("ran-host")
"""

KERNEL_FREE_SRC = """\
from std.gpu.host import DeviceContext


def main():
    var ctx = DeviceContext()
    print("ran-host")
"""

# The exact-file MAX surface beyond the probes above (round 6): Modular's
# `end_to_end_thunk_with_direct_compile.mojo` spellings in one program --
# `with DeviceContext() as ctx`, `enqueue_fill`, a `Pointer[...]` kernel
# parameter, and the kernel reached both directly
# (`enqueue_function[kern]`) and through the compiled value a thunk carries
# (`compile_function[kern]()` then `enqueue_function[compiled]`). The kernel
# increments its output slot so each launch is separately observable
# interpreted: fill writes 0.0, the direct launch makes 1.0, the
# compiled-value launch makes 2.0.
EXACT_SHAPE_SRC = """\
from std.gpu.host import DeviceContext


def kern(out: Pointer[Float32, MutAnyOrigin], n: Int):
    out[0] = out[0] + 1.0


def main():
    with DeviceContext() as ctx:
        var buf = ctx.enqueue_create_buffer[DType.float32](1)
        ctx.enqueue_fill(buf, 0.0)
        print(buf[0])
        var compiled = ctx.compile_function[kern]()
        ctx.enqueue_function[kern](buf, 1, grid_dim=1, block_dim=1)
        print(buf[0])
        ctx.enqueue_function[compiled](buf, 1, grid_dim=1, block_dim=1)
        print(buf[0])
"""

# Interpreted `__name__` reads (round 7): the kernel, the token
# `compile_function[kern]()` answers for it, an alias of the kernel, a
# plain function, the Python-level `getattr` spelling, and an explicit
# assignment over the declared default.
KERNEL_NAME_SRC = """\
from std.gpu.host import DeviceContext


def kern(out: Pointer[Float32, MutAnyOrigin], n: Int):
    out[0] = out[0] + 1.0


def plain(x: Int) -> Int:
    return x + 1


def main():
    with DeviceContext() as ctx:
        var compiled = ctx.compile_function[kern]()
        print(compiled.__name__)
    print(kern.__name__)
    var alias = kern
    print(alias.__name__)
    print(plain.__name__)
    print(getattr(kern, "__name__"))
    var f = plain
    f.__name__ = "renamed"
    print(f.__name__)
"""

# Interpreted `__qualname__`/`__doc__` reads (round 9): the compiled
# kernel token and a plain function answer the declared name / None by
# the member spelling and by Python-level `getattr`, and explicit
# assignments over both defaults stay authoritative.
KERNEL_QUALNAME_DOC_SRC = """\
from std.gpu.host import DeviceContext


def kern(out: Pointer[Float32, MutAnyOrigin], n: Int):
    out[0] = out[0] + 1.0


def plain(x: Int) -> Int:
    return x + 1


def main():
    with DeviceContext() as ctx:
        var compiled = ctx.compile_function[kern]()
        print(compiled.__qualname__)
        print(compiled.__doc__)
        print(getattr(compiled, "__qualname__"))
        print(getattr(compiled, "__doc__", "MISS"))
    print(kern.__qualname__)
    print(kern.__doc__)
    print(plain.__qualname__)
    print(getattr(plain, "__qualname__"))
    print(getattr(plain, "__doc__", "MISS"))
    var f = plain
    f.__qualname__ = "renamed_qual"
    f.__doc__ = "docs"
    print(f.__qualname__)
    print(f.__doc__)
"""

# The wrapper values around a function answer the same defaults
# interpreted: a bound method, a classmethod, an overload set, a
# comptime-bound function and a comptime-bound receiver -- member
# spelling for the first five reads, Python-level `getattr` for the
# rest. `__qualname__` is the declared source name on every
# representation (the compiled path's noted-name default), not a
# CPython-style nested qualname.
FUNCTION_VALUE_QUALNAME_DOC_SRC = """\
struct S:
    def meth(self, x: Int) -> Int:
        return x + 1

    @classmethod
    def cm(cls, x: Int) -> Int:
        return x + 2

    def gm[T: Int](self, x: Int) -> Int:
        return x + T


def over(x: Int) -> Int:
    return x


def over(x: Int, y: Int) -> Int:
    return x + y


def gen[T: Int](x: Int) -> Int:
    return x + T


def main():
    var s = S()
    print(s.meth.__qualname__)
    print(s.meth.__doc__)
    print(S.cm.__qualname__)
    print(over.__qualname__)
    print(over.__doc__)
    print(gen[10].__qualname__)
    print(gen[10].__doc__)
    print(s.gm[3].__qualname__)
    print(getattr(s.meth, "__qualname__"))
    print(getattr(s.meth, "__doc__", "MISS"))
    print(getattr(S.cm, "__name__"))
    print(getattr(over, "__name__"))
    print(getattr(over, "__qualname__"))
    print(getattr(gen[10], "__name__"))
    print(getattr(s.gm[3], "__name__"))
    print(getattr(s.gm[3], "__doc__", "MISS"))
"""

# The wrapper values around a function answer the same declared name
# interpreted: a bound method, an overload set, a comptime-bound
# function.
FUNCTION_VALUE_NAME_SRC = """\
struct S:
    def meth(self, x: Int) -> Int:
        return x + 1


def over(x: Int) -> Int:
    return x


def over(x: Int, y: Int) -> Int:
    return x + y


def gen[T: Int](x: Int) -> Int:
    return x + T


def main():
    var s = S()
    print(s.meth.__name__)
    print(over.__name__)
    print(gen[10].__name__)
"""

# A DEFINITION (a body follows), not the preamble prototype of the same name.
ENTRY_POINT_DEF = r"int64_t _mojo_gpu_kernel_count\(void\)\s*\{"

GENERATE = (
    "import json, re, sys, gimple_codegen as g\n"
    "src = open(sys.argv[1]).read()\n"
    "c = g.compile_to_gimple(src, do_imports=True, filename=sys.argv[1],\n"
    "                        auto_gpu=False, gpu_target=sys.argv[2])\n"
    "j = re.sub(r'\"\\s*\\n\\s*\"', '', c)\n"
    "print(json.dumps({'entries': re.findall(r'\\.visible \\.entry (\\w+)\\(', j),\n"
    "                  'run_names': re.findall(r'_mg_run\\(\"(\\w+)\"', j),\n"
    "                  'count_defs': len(re.findall(%r, c))}))\n" % ENTRY_POINT_DEF
)


def _generate(tmp: Path, name: str, src: str, target: str) -> dict:
    """The generated C's entry linkage names, dispatch names and count."""
    import json

    source = tmp / f"{name}.mojo"
    source.write_text(src)
    r = subprocess.run(
        [sys.executable, "tools/memslot.py", "--gb", "8", "--label", f"gpu-part5-gen-{name}", "--",
         sys.executable, "-c", GENERATE, str(source), target],
        cwd=ROOT, capture_output=True, text=True, timeout=BUILD_TIMEOUT,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    # memcap writes its own banner to stdout; the result is the JSON line.
    (result,) = [ln for ln in r.stdout.splitlines() if ln.startswith("{")][-1:]
    return json.loads(result)


def _interpreted_output(src: str) -> str:
    """Run `src` through the interpreter in-process (the part 7 helper's
    shape) and answer what `main()` printed."""
    import contextlib
    import io

    from fire_compiler import CallExpr, IdentExpr, Parser, py_tokenize
    from myinterpreter import Interpreter

    interp = Interpreter(filename="<test>", argv=["prog"])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        stmts = Parser(py_tokenize(src)).with_filename(
            "<test>").parse_module()
        for stmt in stmts:
            interp.execute(stmt)
        interp.eval_expr(CallExpr(func=IdentExpr(name="main"), args=[]))
    return buf.getvalue()


def _build(tmp: Path, name: str, src: str, extra: list[str]) -> tuple[subprocess.CompletedProcess, Path]:
    source = tmp / f"{name}.mojo"
    source.write_text(src)
    binary = tmp / name
    binary.unlink(missing_ok=True)
    r = subprocess.run(
        [sys.executable, "tools/memslot.py", "--gb", "8", "--label", f"gpu-part5-{name}", "--",
         sys.executable, "fire.py", "build", *extra, "-o", str(binary), str(source)],
        cwd=ROOT, capture_output=True, text=True, timeout=BUILD_TIMEOUT,
    )
    return r, binary


class NvidiaSidecarOneEntryTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="p5-", dir=_scratch()))

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _assert_one_shared_entry(self, g: dict) -> None:
        # Exactly one entry, under its shared-kernel linkage name, and the
        # host dispatch names that same entry: the emitter and the launch
        # wrapper hash one contract through one function, so the name the
        # driver is asked for is the name that was emitted.
        self.assertEqual(len(g["entries"]), 1, msg=g)
        self.assertRegex(g["entries"][0], r"\Ashared_kernel_[0-9a-f]{8}\Z")
        self.assertEqual(g["run_names"], g["entries"], msg=g)
        self.assertEqual(g["count_defs"], 1, msg=g)

    def test_direct_and_thunk_kernel_has_exactly_one_entry(self) -> None:
        g = _generate(self.tmp, "both", DIRECT_AND_THUNK_SRC, "nvidia")
        self._assert_one_shared_entry(g)

    def test_thunk_only_kernel_has_exactly_one_entry(self) -> None:
        g = _generate(self.tmp, "thunk", THUNK_ONLY_SRC, "nvidia")
        self._assert_one_shared_entry(g)

    def test_kernel_free_nvidia_build_still_builds_and_runs(self) -> None:
        r, binary = _build(self.tmp, "free", KERNEL_FREE_SRC, ["--gpu-target", "nvidia"])
        self.assertEqual(r.returncode, 0, msg=(r.stdout + r.stderr)[-4000:])
        run = run_captured([str(binary)])
        self.assertEqual(run.returncode, 0, msg=run.stderr)
        self.assertIn("ran-host", run.stdout)

    def test_exact_shape_nvidia_sidecar_has_exactly_one_entry(self) -> None:
        g = _generate(self.tmp, "exact", EXACT_SHAPE_SRC, "nvidia")
        self._assert_one_shared_entry(g)

    def test_exact_shape_interpreter_runs_the_max_surface(self) -> None:
        # In-process (the part 7 helper's shape): the `with` block, the
        # fill, the direct launch and the launch through the
        # `compile_function` value each take effect in order. Before this
        # round `enqueue_fill` and `compile_function` were missing members
        # of the interpreter's `_MojoDeviceContext` (AttributeError).
        self.assertEqual(_interpreted_output(EXACT_SHAPE_SRC), "0.0\n1.0\n2.0\n")

    def test_host_build_of_the_probe_still_runs(self) -> None:
        r, binary = _build(self.tmp, "host", DIRECT_AND_THUNK_SRC, [])
        self.assertEqual(r.returncode, 0, msg=(r.stdout + r.stderr)[-4000:])
        run = run_captured([str(binary)])
        self.assertEqual(run.returncode, 0, msg=run.stderr)
        self.assertIn("ran-host", run.stdout)


class InterpreterFunctionNameTest(unittest.TestCase):
    """Interpreted `f.__name__` on kernel functions (round 7).

    Before: every read refused with `AttributeError: 'MojoFunction'
    object has no attribute '__name__'` -- the compiled path already
    answered the source name from its function-value note table, the
    interpreter had no arm for it.
    """

    def test_kernel_and_compiled_token_answer_their_source_name(self) -> None:
        self.assertEqual(
            _interpreted_output(KERNEL_NAME_SRC),
            "kern\nkern\nkern\nplain\nkern\nrenamed\n",
        )

    def test_wrapper_values_answer_the_declared_name(self) -> None:
        self.assertEqual(
            _interpreted_output(FUNCTION_VALUE_NAME_SRC),
            "meth\nover\ngen\n",
        )

    def test_non_function_still_refuses_the_read(self) -> None:
        with self.assertRaises(AttributeError):
            _interpreted_output(
                "def main():\n    var x = 5\n    print(x.__name__)\n"
            )

    def test_non_function_still_refuses_qualname_and_misses_getattr(self) -> None:
        with self.assertRaises(AttributeError):
            _interpreted_output(
                "def main():\n    var x = 5\n    print(x.__qualname__)\n"
            )
        # The `getattr` spelling with a default still misses on a
        # non-function (its `__doc__` is the int class's, as CPython's
        # is -- only function VALUES get the None default).
        self.assertEqual(
            _interpreted_output(
                "def main():\n"
                "    var x = 5\n"
                "    print(getattr(x, '__qualname__', 'MISS'))\n"
                "    print(getattr(x, '__name__', 'MISS'))\n"
            ),
            "MISS\nMISS\n",
        )


class InterpreterFunctionQualnameDocTest(unittest.TestCase):
    """Interpreted `f.__qualname__`/`f.__doc__` on function values
    (round 9), by both spellings, on every representation.

    Before: the member `__qualname__` read refused with
    `AttributeError: ... object has no attribute '__qualname__'` on
    every representation; `__doc__` answered the host wrapper class's
    own docstring (the `MojoFunction` class docstring for a plain
    function) instead of None; and Python-level
    `getattr(wrapper, "__name__")` missed on every wrapper value.
    The compiled path already answered the noted name / None
    defaults, so the engines disagreed.
    """

    def test_kernel_token_and_plain_answer_qualname_and_none_doc(self) -> None:
        self.assertEqual(
            _interpreted_output(KERNEL_QUALNAME_DOC_SRC),
            "kern\nNone\nkern\nNone\n"
            "kern\nNone\nplain\nplain\nNone\n"
            "renamed_qual\ndocs\n",
        )

    def test_wrapper_values_answer_qualname_and_none_doc(self) -> None:
        self.assertEqual(
            _interpreted_output(FUNCTION_VALUE_QUALNAME_DOC_SRC),
            "meth\nNone\ncm\nover\nNone\ngen\nNone\ngm\n"
            "meth\nNone\ncm\nover\nover\ngen\ngm\nNone\n",
        )


def _scratch() -> Path:
    scratch = ROOT / ".tmp"
    scratch.mkdir(exist_ok=True)
    return scratch


if __name__ == "__main__":
    unittest.main()
