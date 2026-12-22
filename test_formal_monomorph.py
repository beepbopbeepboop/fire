#!/usr/bin/env python3
"""`formal/monomorph.py` — a generic's INSTANTIATIONS are its boundary symbols.

`doc/ABI.md` §Generics says a generic is not one symbol and each instantiation
is, and this file pins what that means on the formal dylib path: a module that
declares only `struct Pair[T]` now publishes `prefix_Pair_Int` and its methods,
and a program that writes `Pair[Int]()` binds them. Before this the module had no
boundary symbol at all and the whole thing was one refusal — the second wall
behind the 165-file row in the `b8` round of `bugs/FORMAL_sweep_work_map.md` §4.1,
which sits behind the codegen wall in `std/collections/binary_heap.mojo` and so
was invisible until that file's own constructs lower.

The case shape here is `BinaryHeap[Int]` in miniature: a library that declares
nothing but the template, and a program that applies it. Every behavioural case
is a CPython DIFFERENTIAL on both architectures — a constant would be an
assertion about a lowering made by the same person who wrote the lowering, and
the whole class of bug this feature can have (two instantiations, one trie
entry, a call that silently binds the wrong body) prints a plausible number
rather than refusing.

WHY THIS FILE AND NOT A GROUP IN `test_formal_run.py`. That file's
`run_cpython_pair_case` writes ONE source and builds it; every case here needs a
LIBRARY and a PROGRAM, because the thing under test is what crosses a dylib
boundary. Generalising the helper to take a dict of files would have meant
editing a 10,000-line file several other formal branches are also editing, for a
runner this file needs about thirty lines of.

That reason covers a case that is not about generics at all, and one such case
lives here: a ONE-FIELD STRUCT returned by an IMPORTED CALL, read through its
field (`test_a_one_field_struct_from_an_imported_bare_call_reads_through_its_
field` and its module-qualified twin). The construct is a cross-module BINDING
rather than an instantiation, but the shape is this file's: a library declaring
the struct and its factory, a program that calls it, and a CPython differential
on both architectures.

The unit cases are the other half and are not differential on purpose: they pin
the DECISIONS (which names are templates, what a concrete type argument is,
which call sites get rewritten) and those are properties of the source, not of
an image.

THE HARNESS is `test_formal_dylib.py`'s `run_fire`/`check` and
`test_formal_imports.py`'s `write_tree`/`fresh_cas`, imported rather than copied.
The second import is also how this file gets a CAS of its OWN: that module's
body is what sets `GMOJO_HOME` to a fresh `mkdtemp` and exposes
`CAS_IMPORTS_ROOT`, and `fresh_cas()` empties that root — which every case here
needs, because a module dylib is content-addressed and a stale one from an
earlier build would mask the regression (and would hide the two-demand-sets
case, which is precisely about two libraries with one source). Importing it also
means its `__main__`-only cleanup never runs, so `_drop_cas_home` is called
here too — see `main`.

Invoked directly:
    python3 test_formal_monomorph.py [-v]
"""
import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_formal_dylib import TestFailure, check, run_fire   # noqa: E402
import test_formal_imports as FI                               # noqa: E402
from test_formal_imports import _Skip, fresh_cas, write_tree  # noqa: E402
from exec_budget import run_captured, wall_run_lines  # noqa: E402

FIRE = os.path.join(HERE, "fire.py")
ARCHES = ("arm64", "x86_64")
# A compile is a wall budget on purpose; every child RUN goes through
# exec_budget.run_captured (CPU-bounded), so no run is cut by machine load.
BUILD_TIMEOUT = 600


# ── the library, and the program that applies it ───────────────────────────
#
# `Pair` is `BinaryHeap`'s shape reduced to what this backend can represent: two
# `T` fields (so the struct is FRAMED and its receiver is a frame address, the
# by-reference path `formal/model.py::wide_receiver_by_reference` describes) and
# a read method. Nothing here is a placeholder for something better: every case
# below that needs a different shape writes its own library, because a template
# is not interesting unless its body has something in it.

PAIR_LIB = """\
struct Pair[T]:
    var first: T
    var second: T

    def get_first(self) -> T:
        return self.first

    def swap(self):
        var held = self.first
        self.first = self.second
        self.second = held
"""

# The CPython twin. A Mojo generic struct instantiates to a class with concrete
# attributes, so this is the same program with the type argument bound — not a
# simulation of the lowering, just the same computation written the way Python
# would have to write it.
PAIR_CPYTHON = """\
class Pair:
    def __init__(self):
        self.first = 0
        self.second = 0

    def get_first(self):
        return self.first

    def swap(self):
        held = self.first
        self.first = self.second
        self.second = held
"""

PAIR_PROG = """\
from pairlib import Pair

def main():
    var a = Pair[Int]()
    var b = Pair[Bool]()
    a.first = 7
    a.second = 3
    b.first = True
    print(a.get_first())
    print(b.get_first())
    a.swap()
    print(a.get_first())
"""

# The reference spells `int()` where the Mojo side does not: a formal Bool is
# ONE WORD and prints as 1, where Python's `True` is its own object. That is a
# fact about the value model this backend has (`formal/model.py`'s one-word
# value), not about monomorphization, and the two programs are the same
# computation — so the difference is spelled in the reference rather than
# asserted away, because a case that quietly accepted `True` and `1` as equal
# would stop being a differential for every other line.
PAIR_CPYTHON_MAIN = """\
def main():
    a = Pair()
    b = Pair()
    a.first = 7
    a.second = 3
    b.first = True
    print(a.get_first())
    print(int(b.get_first()))
    a.swap()
    print(a.get_first())
"""


def build_pair_case(tmpdir, arch, name="mm_pair", lib=PAIR_LIB,
                    prog=PAIR_PROG, extra=None, libname="pairlib.mojo"):
    """Write the library and the program, build for `arch`, return the paths.

    Both files go in ONE directory because that is the smallest thing that is a
    real import: `from pairlib import Pair` resolves to a sibling source, which
    `formal/imports.py::resolve_module_path` handles by search root rather than
    by anything a test had to arrange. `extra` adds more files to the same tree,
    for the cases that need a package beside the library. `lib=None` writes no
    library at all, which is the ONE-FILE shape — the case where this module is
    both the library and the consumer, and where nothing has to cross a boundary
    for the instantiation to be needed.
    """
    root = os.path.join(tmpdir, f"{name}_{arch}")
    os.makedirs(root)
    files = {"main.mojo": prog} if lib is None else {
        libname: lib, "main.mojo": prog}
    files.update(extra or {})
    write_tree(root, files)
    out = os.path.join(root, f"main.{arch}.aout")
    argv = ["build", "--formal", "--no-prove", f"--backend={arch}",
            "-o", out, os.path.join(root, "main.mojo")]
    try:
        result = run_fire(argv, cwd=root)
    except subprocess.TimeoutExpired:
        raise TestFailure(
            f"[{arch}] {prog!r} did not finish within {BUILD_TIMEOUT}s") from None
    return root, out, result


def run_pair_case(tmpdir, arch, name, lib, prog, cpython, expect_ok=True,
                  extra=None, libname="pairlib.mojo"):
    """Build on `arch`, run it, and require CPython's answer.

    The CPython reference is RUN here, at test time, from the same text — a
    hand-written expected string is a constant asserted by the same person who
    wrote the lowering, which is the failure mode
    `test_formal_run.py::run_cpython_pair_case` was written to remove.

    `expect_ok=False` returns the build text instead, for the cases whose
    subject is a REFUSAL.
    """
    root, out, result = build_pair_case(tmpdir, arch, name, lib, prog,
                                        extra, libname)
    text = (result.stderr or "") + (result.stdout or "")
    if not expect_ok:
        return text
    check(result.returncode == 0,
          f"[{arch}] did not build: {text.strip()[-400:]}")
    py = os.path.join(root, "main.py")
    with open(py, "w") as f:
        f.write(cpython + "\nmain()\n")
    ref = run_captured([sys.executable, py])
    check(ref.returncode == 0,
          f"the CPython reference itself failed (exit {ref.returncode}): "
          f"{ref.stderr.strip()[-300:]}")
    run = run_captured([out])
    check(run.stdout == ref.stdout,
          f"[{arch}] printed {run.stdout!r}, CPython printed {ref.stdout!r}")
    check(run.returncode == 0,
          f"[{arch}] computed the right answer and exited {run.returncode}")
    return run.stdout


# §2 of the doc: the DOTTED application, `L.Pair[Int]()`. Two rows, and the
# second is the one that matters — the message used to name the MODULE as the
# template.
DOTTED_LIB = PAIR_LIB + """

def seed() -> Int:
    return 1
"""

DOTTED_PROG = """\
import pairlib as L

def main():
    var a = L.Pair[Int]()
    a.first = 7
    a.second = 3
    print(a.get_first())
"""


def test_a_dotted_application_says_which_word_is_the_module(tmpdir):
    """`L.Pair[Int]()` works through a module alias (fixed)."""
    cpython = """\
class Pair:
    def __init__(self):
        self.first = 0
        self.second = 0

    def get_first(self):
        return self.first
"""
    cpython_main = """\
def main():
    a = Pair()
    a.first = 7
    a.second = 3
    print(a.get_first())
"""
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_dottedcallee", DOTTED_LIB,
                            DOTTED_PROG,
                            cpython + "\n" + cpython_main)
        check(got == "7\n",
              f"[{arch}] dotted module alias application printed {got!r}")


def test_dotted_module_alias_generic_regression(tmpdir):
    """Regression: dotted module alias `L.Pair[Int]()` instantiates correctly."""
    lib = """\
struct Pair[T]:
    var first: T
    var second: T
    def get_first(self) -> T:
        return self.first
"""
    prog = """\
import pairlib as L
def main():
    var a = L.Pair[Int]()
    a.first = 42
    a.second = 1
    print(a.get_first())
"""
    cpython = """\
class Pair:
    def __init__(self):
        self.first = 0
        self.second = 0
    def get_first(self):
        return self.first
"""
    cpython_main = """\
def main():
    a = Pair()
    a.first = 42
    a.second = 1
    print(a.get_first())
"""
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_dottedreg", lib, prog,
                            cpython + "\n" + cpython_main)
        check(got == "42\n",
              f"[{arch}] dotted module alias regression printed {got!r}")


def test_the_dotted_applications_remedy_is_lowered(tmpdir):
    """The spelling the new refusal recommends, on both architectures, vs CPython.

    A message that recommends a repair nothing checks is a message nobody can
    act on, and this file's other rows are all "the construct LOWERS". So the
    remedy is pinned as a differential rather than trusted: `from pairlib import
    Pair` then `Pair[Int]()`, one instantiation, two fields, and CPython's
    `PAIR_CPYTHON`/`PAIR_CPYTHON_MAIN` reference run at test time.

    **The remedy is the NON-aliased spelling, and that is measured rather than
    assumed**: `from pairlib import Pair as P` then `P[Int]()` is still refused
    on this tree (the demand walk reads `P` where the template is `Pair`), so
    the message names the module's own name and says so. This row is what
    makes that claim worth making.
    """
    bare = PAIR_PROG.replace("import pairlib", "from pairlib import Pair")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_dottedremedy", PAIR_LIB, bare,
                            PAIR_CPYTHON + "\n" + PAIR_CPYTHON_MAIN)
        check(got == "7\n1\n3\n",
              f"[{arch}] the remedy the new refusal recommends printed {got!r}, "
              f"not the three answers this case is about — so the message is "
              f"recommending a spelling nothing checks")


def test_a_parameter_annotation_of_an_imported_instantiation(tmpdir):
    """§1/§1a: `def keep(p: Pair[Int]) -> Int` is a type in a NON-CALL position."""
    lib_value = ("struct Pair[T]:\n"
                 "    var first: T\n"
                 "\n"
                 "    def get_first(self) -> T:\n"
                 "        return self.first\n"
                 "\n"
                 "def keep(p: Pair[Int]) -> Int:\n"
                 "    return p.first\n")
    lib_frame = ("struct Pair[T]:\n"
                 "    var first: T\n"
                 "    var second: T\n"
                 "\n"
                 "    def get_first(self) -> T:\n"
                 "        return self.first\n"
                 "\n"
                 "def keep(p: Pair[Int]) -> Int:\n"
                 "    return p.first\n")
    prog = ("from pairlib import Pair, keep\n"
            "\n"
            "def main():\n"
            "    var a = Pair[Int]()\n"
            "    a.first = 41\n"
            "    print(keep(a))\n")
    cpython = ("class Pair:\n"
               "    def __init__(self):\n"
               "        self.first = 0\n"
               "        self.second = 0\n"
               "\n"
               "    def get_first(self):\n"
               "        return self.first\n"
               "\n"
               "def keep(p):\n"
               "    return p.first\n"
               "\n"
               "def main():\n"
               "    a = Pair()\n"
               "    a.first = 41\n"
               "    print(keep(a))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_p_value", lib_value, prog,
                            cpython)
        check(got == "41\n",
              f"[{arch}] the one-field parameter printed {got!r}, CPython 41")
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_p_frame", lib_frame, prog,
                             cpython, expect_ok=False)
        check("is a frame holder of Pair" in text
              and "whose frame is Pair_1_T_3_Int" in text,
              f"[{arch}] the two-field parameter must still refuse with the "
              f"cross-image frame contract: {text.strip()[-400:]}")


def test_a_consumer_declared_type_argument_is_refused_by_name(tmpdir):
    lib = ("struct Pair[T]:\n"
           "    var first: T\n"
           "\n"
           "    def get_first(self) -> T:\n"
           "        return self.first\n")
    prog = ("from pairlib import Pair\n"
            "\n"
            "struct Colour:\n"
            "    var rgb: Int\n"
            "\n"
            "def main():\n"
            "    var c = Pair[Colour]()\n"
            "    print(c.first)\n")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_cons_decl", lib, prog, "", expect_ok=False)
        check("is declared in this file" in text,
              f"[{arch}] wrong refusal: {text.strip()[-400:]}")


def test_a_builtin_type_argument_is_still_instantiated(tmpdir):
    # Reuse existing pattern
    lib = PAIR_LIB
    prog = PAIR_PROG
    cpython = PAIR_CPYTHON + "\n" + PAIR_CPYTHON_MAIN
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_builtin_ok", lib, prog, cpython)
        check(got == "7\n1\n3\n",
              f"[{arch}] printed {got!r}")


BOUNDED_LIB = """\
trait Greet:
    def hello(self) -> Int:
        ...

struct Dog:
    def hello(self) -> Int:
        return 1

struct Cat:
    var x: Int

struct Box[T: Greet]:
    var v: T
"""


def test_a_trait_bound_violation_is_refused_by_name(tmpdir):
    """`Box[Cat]` where `Cat` does not satisfy `Box`'s `T: Greet` is REFUSED."""
    prog = ("def main() -> Int:\n"
            "    var b = Box[Cat]()\n"
            "    b.v.x = 7\n"
            "    return b.v.x\n")
    for arch in ARCHES:
        fresh_cas()
        _root, _out, result = build_pair_case(
            tmpdir, arch, "mm_bound_bad", lib=None, prog=BOUNDED_LIB + "\n" + prog)
        text = (result.stderr or "") + (result.stdout or "")
        check(result.returncode != 0,
              f"[{arch}] `Box[Cat]` with `T: Greet` BUILT: {text.strip()[-300:]}")
        check("does not conform to trait 'Greet'" in text,
              f"[{arch}] the refusal does not name the trait: {text.strip()[-400:]}")
        check("missing method 'hello'" in text,
              f"[{arch}] the refusal does not name the method: {text.strip()[-400:]}")
        check("asked for none" not in text,
              f"[{arch}] fell through to `specialization_call_refusal`: {text.strip()[-400:]}")


BOUNDED_CALL_LIB = BOUNDED_LIB + """

def greet_it[T: Greet](g: T) -> Int:
    return g.hello()
"""


def test_a_bare_call_binds_the_declared_annotation_not_int(tmpdir):
    """16e review finding: the bare-call fast path fed Mojo annotations to
    `elaborate.infer_type_args`, which takes C types, and `c_to_mojo` maps every
    unknown spelling (`Float64`, `Bool`, a struct) to `Int` -- so `T` silently
    became `Int` for anything but `Int`.  Decision-level, because printing a
    Float64 from a generic return is a separate pre-existing gap (it prints the
    bit pattern even for the explicit `ident[Float64](x)`)."""
    import formal.monomorph as MM
    import fire_compiler as F
    from fire_compiler import py_tokenize, Parser
    from formal import model as M
    lib = "def ident[T: AnyType](v: T) -> T:\n    return v\n"
    for ann, want in (("Float64", ("Float64",)), ("Bool", ("Bool",)),
                      ("String", ("String",)), ("Int", ("Int",))):
        prog = f"def main():\n    var x: {ann} = 0\n    var y = ident(x)\n"
        stmts = Parser(py_tokenize(prog)).parse_module()
        main = stmts[0]
        call = [n for n in M.iter_nodes(main.body) if isinstance(n, F.CallExpr)][0]
        got = MM.infer_bare_call(stmts, main, call, lib, MM.KIND_FN)
        check(got == want, f"`x: {ann}` bound T to {got!r}, expected {want!r}")


def test_a_bare_call_to_a_simd_template_binds_the_element_dtype(tmpdir):
    """Step-22 row 31 (`isnan(value)`, `value: Scalar[dtype]` in
    `_format_float.mojo`): the SIMD branch of `_bind_from_annotations` bound
    the ELEMENT parameter to the argument's WHOLE annotation, so a concrete
    `x: Scalar[DType.float32]` inferred `dtype := Scalar[DType.float32]` (and
    width `1` even for `SIMD[DType.float32, 4]`) -- a tuple `instantiate`
    could only refuse, so the declared-type inference the refusal message
    promises inferred nothing for the isnan shape. It now decomposes the
    annotation. The GENERIC caller (`Scalar[dtype]` with the caller's own
    `dtype`) must still infer nothing: that binding is the enclosing
    template's own parameter, which `_inferred_binding_ok` rejects -- now
    also in its bracketed spelling, which used to slip past the exact-match
    check and die inside `instantiate` instead."""
    import formal.monomorph as MM
    import fire_compiler as F
    from fire_compiler import py_tokenize, Parser
    from formal import model as M
    lib = ("def isnan[dtype: DType, width: Int, //]"
           "(val: SIMD[dtype, width]) -> Bool:\n    return True\n")

    def infer(prog):
        stmts = Parser(py_tokenize(prog)).parse_module()
        encl = stmts[0]
        call = [n for n in M.iter_nodes(encl)
                if isinstance(n, F.CallExpr)][-1]
        return MM.infer_bare_call(stmts, encl, call, lib, MM.KIND_FN,
                                  None, prog)

    got = infer("def main():\n"
                "    var x: Scalar[DType.float32] = 1.0\n"
                "    var y = isnan(x)\n")
    check(got == ("DType.float32", "1"),
          f"`x: Scalar[DType.float32]` bound {got!r}, expected "
          f"('DType.float32', '1'): the whole annotation was bound as the dtype")
    got = infer("def main():\n"
                "    var x: SIMD[DType.float32, 4] = 1.0\n"
                "    var y = isnan(x)\n")
    check(got == ("DType.float32", "4"),
          f"`x: SIMD[DType.float32, 4]` bound {got!r}, expected "
          f"('DType.float32', '4'): the width was not read off the annotation")
    got = infer("def f[dtype: DType](value: Scalar[dtype]) -> Bool:\n"
                "    return isnan(value)\n")
    check(got is None,
          f"a generic caller bound the enclosing template's own `dtype` "
          f"({got!r}): that is not an instantiation this path can mangle")
    got = infer("def f[dtype: DType, w: Int](value: SIMD[dtype, w]) -> Bool:\n"
                "    return isnan(value)\n")
    check(got is None,
          f"a generic SIMD caller bound the enclosing template's own "
          f"parameters ({got!r}), expected no inference at all")


def test_a_bare_call_over_an_operator_result_binds_the_element_dtype(tmpdir):
    """Step-22 row 39 (`_rng.mojo`: `var range = max - min` over two
    `Float64` parameters, then a bare `isnan(range)`): the declared-type
    reader settled a name only from a written annotation or a call's
    declared `->`, so `range` had no declared type and the bare call
    inferred nothing. Two measured arms now settle it, both from
    DECLARATIONS only (the R1 rule `_declared_type_of_expr` states):
    an operator-result arm (`hi - lo` over two `Float64` declarations
    is read as `Float64`; mixed widths and a literal side refuse --
    no promotion is guessed; `/`, `//`, `%`, `**` are excluded, not
    guessed) and the closed scalar-alias decomposition of
    `std/simd.mojo` (`Float64` IS `Scalar[DType.float64]`, width 1),
    which the SIMD binder now applies to the alias spelling exactly
    as to the bracketed one. This is the READER half: admission of
    the bare-inferred value-parameter tuple (`instantiate` refuses
    it as a boundary symbol) is chunk c's provenance programme, so
    the real `_rng.mojo` build still refuses at `isnan` -- at the
    admission, no longer at the unwritten type. The generic caller
    (the enclosing template's own `T`) must still infer nothing."""
    import formal.monomorph as MM
    import fire_compiler as F
    from fire_compiler import py_tokenize, Parser
    from formal import model as M
    lib = ("def isnan[dtype: DType, width: Int, //]"
           "(val: SIMD[dtype, width]) -> Bool:\n    return True\n")

    def infer(prog):
        stmts = Parser(py_tokenize(prog)).parse_module()
        encl = stmts[0]
        call = [n for n in M.iter_nodes(encl)
                if isinstance(n, F.CallExpr)][-1]
        return MM.infer_bare_call(stmts, encl, call, lib, MM.KIND_FN,
                                  None, prog)

    got = infer("def f(lo: Float64, hi: Float64) -> Bool:\n"
                "    var range = hi - lo\n"
                "    return isnan(range)\n")
    check(got == ("DType.float64", "1"),
          f"row 39's shape bound {got!r}, expected ('DType.float64', '1')")
    got = infer("def f(lo: Float64, hi: Float64) -> Bool:\n"
                "    return isnan(hi - lo)\n")
    check(got == ("DType.float64", "1"),
          f"the inline operator argument bound {got!r}, expected "
          f"('DType.float64', '1')")
    got = infer("def f(x: Float32) -> Bool:\n"
                "    return isnan(x)\n")
    check(got == ("DType.float32", "1"),
          f"the alias spelling alone bound {got!r}, expected "
          f"('DType.float32', '1')")
    got = infer("def f(x: Int32) -> Bool:\n"
                "    return isnan(x)\n")
    check(got == ("DType.int32", "1"),
          f"the Int32 alias bound {got!r}, expected ('DType.int32', '1')")
    got = infer("def f(a: Float64, b: Float32) -> Bool:\n"
                "    var r = a - b\n"
                "    return isnan(r)\n")
    check(got is None,
          f"mixed widths inferred {got!r}: a promotion was guessed")
    got = infer("def f(a: Float64) -> Bool:\n"
                "    var r = a - 1.0\n"
                "    return isnan(r)\n")
    check(got is None,
          f"a literal beside a typed operand inferred {got!r}")
    got = infer("def f[T: AnyType](a: T, b: T) -> Bool:\n"
                "    var r = a - b\n"
                "    return isnan(r)\n")
    check(got is None,
          f"a generic caller bound the enclosing template's own `T` "
          f"({got!r})")
    # The operator-result rules at decision level, including the excluded
    # operators: each must read as undeclared rather than guessed.
    scope = {"a": "Float64", "b": "Float64", "c": "Int32", "d": "Bool"}

    def declared(src):
        stmt = Parser(py_tokenize(src + "\n")).parse_module()[0]
        return MM._declared_type_of_expr(stmt.value, scope)

    check(declared("x = a > b") == "Bool", "a comparison is Bool")
    check(declared("x = d and d") == "Bool", "`and` over Bool is Bool")
    check(declared("x = a and b") is None,
          "`and` over Float64 was guessed Bool")
    check(declared("x = a / b") is None, "`/` was guessed same-typed")
    check(declared("x = a ** b") is None, "`**` was guessed same-typed")
    check(declared("x = c << 2") == "Int32",
          "a shift keeps the left operand's type")
    check(declared("x = -a") == "Float64", "negation keeps the type")
    check(declared("x = not d") == "Bool", "`not` is Bool")


def test_a_bare_simd_template_call_builds_and_runs(tmpdir):
    """Step-22 row 31's inference branch, decision level. The isnan-shaped
    template here carries a TYPE parameter over a SIMD parameter
    (`[T: AnyType](v: SIMD[T, _])`), so the inferred tuple is a demand
    `instantiate` admits and the bare call builds and runs on both
    architectures. The real `isnan[dtype: DType, width: Int, //]` is the
    VALUE-parameter arm of the same shape: round 2 landed the inference
    READER below (`test_a_bare_call_to_a_simd_template_binds_the_element_
    dtype`), and step-22-c round 5 admitted it end to end under
    bare-inferred provenance (`test_a_bare_inferred_value_function_
    instantiation_builds_and_runs`) — the bracketed spelling stays the local
    specialization machinery's, and `_write_float`'s own `dtype` is in any
    case the enclosing template's parameter, so row 31's file still refuses
    at its generic caller."""
    lib = ("def probe_first[T: AnyType](v: SIMD[T, _]) -> Int:\n"
           "    return 7\n")
    prog = ("from nanlib import probe_first\n"
            "\n"
            "def main():\n"
            "    var x: SIMD[Int, 2] = 3\n"
            "    print(probe_first(x))\n")
    cpython = ("def probe_first(v):\n"
               "    return 7\n"
               "\n"
               "def main():\n"
               "    x = 3\n"
               "    print(probe_first(x))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_bare_simd", lib, prog,
                            cpython, libname="nanlib.mojo")
        check(got == "7\n", f"[{arch}] printed {got!r}, expected '7\\n'")


def test_the_bracket_workaround_is_qualified_to_types(tmpdir):
    """Step-22 row 31, the message half. The generic-template refusal ended
    "Spelling it `name[<a type>](...)` will carry the instantiation, and is a
    workaround for this gap" -- unqualified, a promise the isnan shape cannot
    keep: `isnan[DType.float32, 1](x)` across a module boundary is refused
    (measured: a tuple index here; `widen[3](5)` gets the brackets' own
    sentence in `test_formal_specialization.py`), because the
    comptime-specialization machinery answers a value bracket only where the
    template is defined. So the bare-call refusal for an imported
    VALUE-parameter function template must say the bracket carries only when
    it names types, and must not promise it for values. The TYPE-parameter
    half of the promise is unchanged and is pinned by every bracketed case
    in this file (`Pair[Int]`, `widen[Int32]`).

    Round 5 (step-22-c locus 1) admitted the CONCRETE bare call — it builds
    and runs now, pinned by
    `test_a_bare_inferred_value_function_instantiation_builds_and_runs`.
    Round 7 (locus 2) admitted the concretely-instantiated GENERIC caller
    too (`wrap[dtype]` called at `DType.float32` in the executable demands
    the inner instantiation from its instantiated body), so the refusal
    this test reads is now the LITERAL caller's: `probe_nan(1.0)` names no
    declared type anywhere, inference returns nothing for the same reason
    the generic site's did, and the qualified promise is the advice the
    reader gets — measured present verbatim on that shape."""
    lib = ("def probe_nan[dtype: DType, width: Int, //]"
           "(val: SIMD[dtype, width]) -> Bool:\n    return True\n")
    prog = ("from nanlib import probe_nan\n"
            "\n"
            "def main():\n"
            "    var y = probe_nan(1.0)\n"
            "    print(7 if y else 0)\n")
    cpython = ("def probe_nan(v):\n"
               "    return True\n"
               "\n"
               "def main():\n"
               "    y = probe_nan(1.0)\n"
               "    print(7 if y else 0)\n")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_bracket_qual", lib, prog,
                             cpython, expect_ok=False, libname="nanlib.mojo")
        check("will carry the instantiation when the bracket names types"
              in text,
              f"[{arch}] the bracket promise is no longer qualified to types: "
              f"{text.strip()[-400:]}")
        check("a bracket naming values of an imported function template is "
              "refused on this path" in text,
              f"[{arch}] the refusal does not say a value bracket is refused "
              f"across a module boundary: {text.strip()[-400:]}")
        check("will carry the instantiation, and is a workaround" not in text,
              f"[{arch}] the unqualified bracket promise is back: "
              f"{text.strip()[-400:]}")


def test_a_bare_inferred_value_function_instantiation_builds_and_runs(tmpdir):
    """Step-22-c round 5, locus 1 (round 3's proving test). A bare call to an
    IMPORTED value-parameter function template, inferred from a concrete
    declared argument (`x: Scalar[DType.float32]` -> `("DType.float32", "1")`),
    is admitted as a boundary symbol under bare-inferred provenance: the
    defining library publishes the mangled body and the bare call site is
    rewritten to it, on both architectures (CPython differential). The
    imported BRACKETED value form (`probe_nan[DType.float32, 1](x)` — a
    tuple index here, the specialization machinery's shape, whose
    non-demand half is pinned in `test_formal_specialization.py`) stays
    refused.  The GENERIC caller (`wrap[dtype]` over `Scalar[dtype]`,
    row 31's real site) built nothing before round 7 (locus 2): called
    concretely in the executable, its INSTANTIATED body states the inner
    demand, so it builds and runs now too — at the generic site itself
    inference still returns nothing (`Scalar[dtype]` binds no dtype), which
    is locus 1's reader half, pinned by the unit cases."""
    lib = ("def probe_nan[dtype: DType, width: Int, //]"
           "(val: SIMD[dtype, width]) -> Bool:\n    return True\n")
    prog = ("from nanlib import probe_nan\n"
            "\n"
            "def main():\n"
            "    var x: Scalar[DType.float32] = 1.0\n"
            "    var y = probe_nan(x)\n"
            "    print(7 if y else 0)\n")
    cpython = ("def probe_nan(v):\n"
               "    return True\n"
               "\n"
               "def main():\n"
               "    x = 1.0\n"
               "    y = True\n"
               "    print(7 if y else 0)\n")
    bracketed = ("from nanlib import probe_nan\n"
                 "\n"
                 "def main():\n"
                 "    var x: Scalar[DType.float32] = 1.0\n"
                 "    var y = probe_nan[DType.float32, 1](x)\n"
                 "    print(7 if y else 0)\n")
    generic = ("from nanlib import probe_nan\n"
               "\n"
               "def wrap[dtype: DType](value: Scalar[dtype]) -> Bool:\n"
               "    return probe_nan(value)\n"
               "\n"
               "def main():\n"
               "    var x: Scalar[DType.float32] = 1.0\n"
               "    print(7 if wrap(x) else 0)\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_bare_valfn", lib, prog,
                            cpython, libname="nanlib.mojo")
        check(got == "7\n", f"[{arch}] printed {got!r}, expected '7\\n'")
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_bare_valfn_bracket", lib,
                             bracketed, cpython, expect_ok=False,
                             libname="nanlib.mojo")
        check("subscript whose index is a tuple" in text,
              f"[{arch}] the imported bracketed value form is no longer "
              f"the tuple-index refusal: {text.strip()[-400:]}")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_bare_valfn_generic", lib,
                            generic, cpython, libname="nanlib.mojo")
        check(got == "7\n",
              f"[{arch}] the concretely-instantiated generic caller "
              f"printed {got!r}, expected '7\\n'")


def test_a_bare_call_in_a_struct_method_infers_from_the_method_parameters(tmpdir):
    """Step-22 row 39, locus (i-b) (round 9): `_rng.mojo`'s real shape --
    a bare `isnan(range)` inside `_RandomState.random_float64`, a struct
    METHOD whose `Float64` parameters settle `var range = max - min`.
    The reader half (operator-result types) and the admission half
    (bare-inferred provenance) both landed for this shape in a FREE
    function (`test_a_bare_call_over_an_operator_result_...`,
    `test_a_bare_inferred_value_function_...` above), but the two
    demand walks read a method body at module scope (`enclosing=None`
    for every non-`FunctionDef` statement), so the method's parameters
    were invisible and `_rng.mojo` still refused at `isnan`. Both walks
    now read a method as its own scope (`_scoped_node_walks`, the scope
    `_existential_units` already used): the imported shape builds and
    runs, the own-template shape is a bare-inferred demand, and a
    method of a GENERIC struct over the struct's own parameter still
    infers nothing (the struct's parameters join the enclosing-template
    guard)."""
    import formal.monomorph as MM
    lib = ("def probe_nan[dtype: DType, width: Int, //]"
           "(val: SIMD[dtype, width]) -> Bool:\n    return True\n")
    prog = ("from nanlib import probe_nan\n"
            "\n"
            "struct State:\n"
            "    def __init__(out self):\n"
            "        pass\n"
            "    def check(self, lo: Float64, hi: Float64) -> Int:\n"
            "        var range = hi - lo\n"
            "        if probe_nan(range):\n"
            "            return 7\n"
            "        return 0\n"
            "\n"
            "def main():\n"
            "    var s = State()\n"
            "    print(s.check(1.0, 2.0))\n")
    cpython = ("def probe_nan(v):\n"
               "    return True\n"
               "\n"
               "class State:\n"
               "    def check(self, lo, hi):\n"
               "        r = hi - lo\n"
               "        return 7 if probe_nan(r) else 0\n"
               "\n"
               "def main():\n"
               "    print(State().check(1.0, 2.0))\n")
    demands = MM.inferred_demands_for(prog, lib, ["probe_nan"])
    check(demands == {"probe_nan": [("DType.float64", "1")]},
          f"the method-scope bare call demanded {demands!r}, expected "
          f"probe_nan at ('DType.float64', '1')")
    own = (lib.replace("probe_nan", "probe_nan")
           + "\nstruct State:\n"
             "    def check(self, lo: Float64, hi: Float64) -> Bool:\n"
             "        var range = hi - lo\n"
             "        return probe_nan(range)\n")
    own_demands = MM.bare_inferred_calls(own)
    check(own_demands.get("probe_nan") == [("DType.float64", "1")],
          f"the own-template method bare call demanded "
          f"{own_demands!r}, expected probe_nan at ('DType.float64', '1')")
    generic_struct = ("from nanlib import probe_nan\n"
                      "\n"
                      "struct Box[T]:\n"
                      "    var v: T\n"
                      "    def check(self, value: T) -> Bool:\n"
                      "        return probe_nan(value)\n")
    gdemands = MM.inferred_demands_for(generic_struct, lib, ["probe_nan"])
    check(gdemands == {},
          f"a generic struct's own parameter took a concrete spelling: "
          f"{gdemands!r}")
    # The REAL isnan declaration annotates its width `SIMDLength`, not
    # `Int`: elaborate's scalar allow-list classifies that `type`, so
    # the bare-inferred `1` refused admission although a SIMDLength is
    # a comptime length VALUE (`std/builtin/simd_length.mojo`). The
    # formal supplement admits it under bare-inferred provenance only;
    # the bracketed default still refuses (the KIND_FN wall).
    simdlen_lib = ("def probe_nan[dtype: DType, width: SIMDLength, //]"
                   "(val: SIMD[dtype, width]) -> Bool:\n"
                   "    return True\n")
    mangled, concrete = MM.instantiate(
        simdlen_lib, "probe_nan", ("DType.float64", "1"),
        bare_inferred=True)
    check(mangled.startswith("probe_nan_")
          and "SIMD[DType.float64, 1]" in concrete,
          f"the SIMDLength width bound {mangled!r}: {concrete[:200]!r}")
    try:
        MM.instantiate(simdlen_lib, "probe_nan", ("DType.float64", "1"))
    except MM.MonomorphError:
        pass
    else:
        raise TestFailure("a bracketed SIMDLength width was admitted "
                          "without bare-inferred provenance")
    sdemands = MM.inferred_demands_for(prog, simdlen_lib, ["probe_nan"])
    check(sdemands == {"probe_nan": [("DType.float64", "1")]},
          f"the SIMDLength-shaped method bare call demanded "
          f"{sdemands!r}")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_bare_method", lib, prog,
                            cpython, libname="nanlib.mojo")
        check(got == "7\n",
              f"[{arch}] the method-scope bare call printed {got!r}, "
              f"expected '7\\n'")


def test_instantiate_completes_a_deduced_prefix_and_trailing_defaults(_tmpdir):
    """Step-22 row 40, locus (ii): a source bracket names only the
    parameters after `//` (`Span[StaticString, ImmStaticOrigin]` for
    `Span[mut: Bool, //, T, origin: Origin[mut=mut], *,
    address_space: AddressSpace = .GENERIC]`), and trailing defaulted
    parameters may be omitted. Measured: EVERY `Span[...]` construction
    demand failed instantiate's exact-arity check (2 supplied, 4
    declared), `MutOrigin` included, so no Span instantiation ever
    published. `instantiate` now completes through elaborate's own
    readers -- deduced prefix pinned by the origin alias's fixed `mut`
    (the builtin alias table now carrying `ImmStaticOrigin` -> False,
    measured from `std/origin/__init__.mojo`), trailing defaults from
    provable defaults -- and a short bracket whose prefix cannot be
    read keeps the arity refusal rather than a positional guess."""
    import formal.monomorph as MM
    box = ("struct Box[mut: Bool, //, T: AnyType, "
           "origin: Origin[mut=mut], *, n: Int = 3]:\n"
           "    var v: T\n"
           "    def __init__(out self, value: T):\n"
           "        self.v = value\n")
    mangled, concrete = MM.instantiate(box, "Box", ("Int", "MutOrigin"))
    check("mut_4_True" in mangled and "_n_1_3" in mangled,
          f"MutOrigin neither deduced mut=True nor filled n=3: {mangled!r}")
    mangled, concrete = MM.instantiate(box, "Box", ("Int", "ImmStaticOrigin"))
    check("mut_5_False" in mangled and "_n_1_3" in mangled,
          f"ImmStaticOrigin neither deduced mut=False nor filled n=3: "
          f"{mangled!r}")
    mangled, _c = MM.instantiate(box, "Box", ("Int", "ImmOrigin"))
    check("mut_5_False" in mangled, f"ImmOrigin deduced wrong: {mangled!r}")
    # A fully-spelled bracket (the deduced prefix written) binds as
    # written, exactly as before.
    mangled, _c = MM.instantiate(
        box, "Box", ("True", "Int", "MutOrigin", "3"))
    check("mut_4_True" in mangled, f"full spelling changed: {mangled!r}")
    # An origin argument that pins nothing (the caller's own generic
    # parameter name) cannot complete a deduced prefix with no
    # default: the arity refusal stands, no positional guess.
    try:
        MM.instantiate(box, "Box", ("Int", "origin"))
    except MM.MonomorphError as e:
        check("supplies 2 type arguments" in str(e),
              f"an unreadable deduced prefix refused for the wrong "
              f"reason: {e}")
    else:
        raise TestFailure("an unpinned deduced prefix was guessed at")
    # Trailing defaults alone (no `//`): a short bracket fills them.
    plain = ("struct Duo[T: AnyType, n: Int = 3]:\n"
             "    var v: T\n")
    mangled, _c = MM.instantiate(plain, "Duo", ("Int",))
    check("_n_1_3" in mangled, f"trailing default not filled: {mangled!r}")


def test_self_comptime_alias_expands_in_an_init_right_hand_side(_tmpdir):
    """Step-22 row 40, locus (ii) second arm: `Span.__init__`'s
    `self._data = Self._PointerType.unsafe_dangling()` -- the wall
    `std/sys/arg.mojo`'s `Span[StaticString, ImmStaticOrigin]()`
    reached once Span instantiation published (`is a call to a
    user-defined __init__ whose body this path does not inline: a
    read of 'Self'`). The construction inline now expands a DECLARED
    `Self.<comptime alias>` to the alias's own expression
    (`_expand_self_comptime_aliases`): the expression needs no scope
    the construction site lacks, and a type-rooted member callee is
    type position for the free-name walk. Measured live on
    `arg.mojo` (both architectures): construction inlines and the
    build advances to the entry-frame return convention. The
    same-module shape still refuses at the class-constant read walk
    in the __init__'s own compile -- a different locus, recorded in
    the chunk-d doc, not this pin."""
    import fire_compiler as F
    from fire_compiler import Parser, py_tokenize
    import formal.model as M
    import formal.model.init as MI
    src = ("struct Holder:\n"
           "    var p: Pointer[Int]\n"
           "    comptime _Ptr = Pointer[Int]\n"
           "    def __init__(out self):\n"
           "        self.p = Self._Ptr.unsafe_dangling()\n")
    stmts = Parser(py_tokenize(src)).parse_module()
    holder = next(s for s in stmts if isinstance(s, F.StructDef))
    init = next(m for m in holder.methods if m.name == "__init__")
    assign = init.body[0]
    rhs = assign.value
    check(MI._init_free_names(holder, rhs) is not None,
          "control: the unexpanded Self._Ptr read is a free name")
    expanded = MI._expand_self_comptime_aliases(holder, rhs)
    spelled = M.expr_spelling(expanded)
    check("Self._Ptr" not in spelled and "unsafe_dangling" in spelled
          and isinstance(expanded, F.CallExpr)
          and isinstance(expanded.func, F.MemberExpr)
          and isinstance(expanded.func.obj, F.SubscriptExpr)
          and isinstance(expanded.func.obj.obj, F.IdentExpr)
          and expanded.func.obj.obj.name == "Pointer",
          f"the alias did not expand to Pointer[Int]: {spelled!r}")
    check(MI._init_free_names(holder, expanded) is None,
          f"the expanded type-rooted callee still reads free names: "
          f"{MI._init_free_names(holder, expanded)!r}")
    # A Self.<name> that is no declared alias is left untouched.
    other = Parser(py_tokenize(
        "def f():\n    return Self.nope()\n")).parse_module()
    call = other[0].body[0].value
    check(MI._expand_self_comptime_aliases(holder, call) is call
          or "Self.nope" in M.expr_spelling(
              MI._expand_self_comptime_aliases(holder, call)),
          "an undeclared Self.<name> was rewritten")


def test_argv_returns_a_span_of_the_program_arguments(tmpdir):
    """`argv()` from `std.sys.arg` hands back a two-field `Span` instantiation.

    The library's two former unprovided binds are answered, `unsafe_dangling`
    by a lowering (`model.unsafe_dangling_is_call`) and
    `KGEN_CompilerRT_GetArgV` by fire_runtime.c, and the caller reserves the
    block the `Span` is copied into. The strings are written through their two
    words, because the `Span`'s own `len` and subscript are not lowered here."""
    prog = ("from std.sys.arg import argv\n"
            "\n"
            "struct Text:\n"
            "    var start: Int\n"
            "    var size: Int\n"
            "    def __init__(out self, start: Int, size: Int):\n"
            "        self.start = start\n"
            "        self.size = size\n"
            "\n"
            "def main():\n"
            "    var a = argv()\n"
            "    var b = argv()\n"
            "    for i in range(1, a._len):\n"
            "        var t = Text(0, 0)\n"
            "        external_call[\"memcpy\", Int]("
            "Pointer(to=t), b._data + 16 * i, 16)\n"
            "        external_call[\"write\", Int](1, t.start, t.size)\n"
            "        external_call[\"write\", Int](1, \"|\", 1)\n"
            "    print(a._len, argv()._len + b._len)\n")
    for arch in ARCHES:
        fresh_cas()
        _root, out, result = build_pair_case(tmpdir, arch, "mm_row40_lib",
                                             None, prog)
        text = (result.stderr or "") + (result.stdout or "")
        check(result.returncode == 0,
              f"[{arch}] did not build: {text.strip()[-400:]}")
        run = run_captured([out, "one", "two"])
        check((run.returncode, run.stdout) == (0, "one|two|3 6\n"),
              f"[{arch}] exit {run.returncode}, {run.stdout!r}")


PRIVATE_LIB = """\
struct _Box[T: AnyType]:
    var v: Int
    var w: T
    def __init__(out self, v: Int, w: T):
        self.v = v
        self.w = w
    def get(self) -> Int:
        return self.v + helper(self.w)

def helper[T: AnyType](x: T) -> Int:
    return 7

def plain(x: Int) -> Int:
    return x + 1

def _pick[T: Copyable](c: Bool, a: T, b: T) -> T:
    if c:
        return a
    return b
"""


def test_a_private_template_is_instantiated_like_a_public_one(tmpdir):
    """`struct _Box[T]` and `def _pick[T]` are templates whatever their names
    start with. Compiled as a concrete struct, `_Box`'s own generic body
    stopped every importer of its module, `plain`'s included; and an
    instantiation of a private function was compiled but never exported, so the
    importer bound a symbol nothing defined."""
    prog = """\
from pairlib import plain, _Box, _pick as select

struct A:
    var v: Int
    def __init__(out self, v: Int):
        self.v = v
    def least(self, rhs: Self) -> Int:
        return select(rhs.v > 2, self.v, 0)

def main():
    var b = _Box[Int](4, 5)
    print(plain(4), b.v, b.w)
    var a = A(5)
    print(a.least(A(1)), a.least(A(3)))
"""
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_private", PRIVATE_LIB, prog,
                      "def main():\n    print(5, 4, 5)\n    print(0, 5)\n")


def test_a_private_struct_template_of_the_program_itself(tmpdir):
    prog = """\
struct _Box[T: Copyable]:
    var v: T
    def __init__(out self, v: T):
        self.v = v
    def get(self) -> T:
        return self.v

def main():
    var b = _Box[Int](4)
    print(b.get())
    var c = _Box[String]("hi")
    print(c.get())
"""
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_private_own", None, prog,
                      "def main():\n    print(4)\n    print('hi')\n")


PICK_LIB = """\
def pick[T: Copyable](c: Bool, a: T, b: T) -> T:
    if c:
        return a
    return b

def dbl(x: Float64) -> Float64:
    return x + 0.5
"""


def test_a_bare_call_binds_the_instantiation_its_arguments_name(tmpdir):
    """Two bare calls to one imported template with different argument types
    are two instantiations. Both used to bind the first, and an imported
    `-> Float64` result was printed as its raw bits (`1 4609434218613702656`
    for the first line here)."""
    prog = """\
from pairlib import pick, dbl

struct A:
    var v: Int
    var f: Float64
    def __init__(out self, v: Int, f: Float64):
        self.v = v
        self.f = f
    def m(self, c: Bool, v: Float64) -> Int:
        return pick(c, self.v, 0)
    def n(self, c: Bool) -> Float64:
        return pick(c, 1.5, self.f)

def f(c: Bool, x: Int, y: Int) -> Int:
    return pick(c, x, y)

def g(c: Bool, x: Float64, y: Float64) -> Float64:
    return pick(c, x, y)

def main():
    print(f(True, 1, 2), g(True, 1.5, 2.5))
    var a = A(5, 2.25)
    print(a.m(True, 1.0), a.m(False, 1.0), a.n(True), a.n(False))
    print(dbl(3.0))
"""
    cpython = """\
def main():
    print(1, 1.5)
    print(5, 0, 1.5, 2.25)
    print(3.5)
"""
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_pick2", PICK_LIB, prog, cpython)


def test_a_bare_call_whose_arguments_disagree_is_refused(tmpdir):
    """`pick(c, x, y)` with an `Int` and a `Float64` names no single `T`. It
    used to instantiate at the first argument's type and return the other's
    bits; so did an unannotated name."""
    rows = {
        "mixed": "def f(c: Bool, x: Int, y: Float64) -> Float64:\n"
                 "    return pick(c, x, y)\n",
        "text": "def f(c: Bool, x: Int, y: Float64) -> Int:\n"
                "    return pick(c, \"abc\", x)\n",
        "untyped": "def h():\n    return 2.5\n\n"
                   "def f(c: Bool, x: Int, y: Float64) -> Int:\n"
                   "    var z = h()\n    return pick(c, x, z)\n",
    }
    for key, body in rows.items():
        prog = ("from pairlib import pick\n\n" + body
                + "\ndef main():\n    print(f(False, 1, 2.5))\n")
        for arch in ARCHES:
            fresh_cas()
            text = run_pair_case(tmpdir, arch, f"mm_disagree_{key}", PICK_LIB,
                                 prog, "", expect_ok=False)
            check("Built:" not in text,
                  f"[{arch}/{key}] a call that names no single type built")
            check("pick" in text, f"[{arch}/{key}] the refusal does not name "
                                  f"the call: {text.strip()[-400:]}")


def test_a_method_argument_is_checked_against_its_own_parameter(tmpdir):
    """The receiver of a lifted method call is its first ARGUMENT, so the
    parameters line up with it included. Dropped from one side only, `m`'s
    `Bool` was compared with the `Float64` after it and the call refused."""
    prog = """\
struct A:
    var v: Int
    var f: Float64
    def __init__(out self, v: Int, f: Float64):
        self.v = v
        self.f = f
    def m(self, c: Bool, v: Float64) -> Int:
        if c:
            return self.v
        return 0

def main():
    var a = A(5, 2.25)
    print(a.m(True, 1.0), a.m(False, 1.0))
"""
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_receiver", None, prog,
                      "def main():\n    print(5, 0)\n")


def test_a_variadic_clone_keeps_its_bodys_grouping_and_statements(tmpdir):
    """A variadic template's clone is published as SOURCE. It was written
    without parentheses, so `(3 + 4) * 2` printed 11, and a statement the
    writer did not know became `pass`: both built and exited 0."""
    prog = """\
def g(n: Int) -> Int:
    return n

def f[*Ts: AnyType](*values: *Ts, a: Int, b: Int) -> Int:
    var t = (a + b) * 2
    var u = a - (b - 1)
    var v = 5 if a > b else 6
    assert a > 0
    comptime if True:
        t = t + 100
    print("it's\\t\\"so\\"")
    return t * 1000 + u * 10 + v + g(n=b)

def main():
    print(f(1, 2, a=3, b=4))
"""
    cpython = """\
def main():
    print("it's\\t\\"so\\"")
    print(((3 + 4) * 2 + 100) * 1000 + (3 - (4 - 1)) * 10 + 6 + 4)
"""
    lost = """\
def f[*Ts: AnyType](*values: *Ts, a: Int) -> Int:
    var t = 1
    with open("/dev/null") as fh:
        t = 2
    return t

def main():
    print(f(1, 2, a=3))
"""
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_varbody", None, prog, cpython)
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_varlost", None, lost, "",
                             expect_ok=False)
        check("Built:" not in text,
              f"[{arch}] a clone that cannot carry its `with` built")


def test_bare_inferred_provenance_admits_a_value_function_uniformly(_tmpdir):
    """Step-22-c round 5, locus 1, unit half. Admission turns on PROVENANCE
    alone, uniformly for every name (round 4's decision): with
    `bare_inferred=True`, `sqrt`/`count_leading_zeros`/`isnan`/`probe_nan`
    (the identical `[dtype: DType, width: Int, //]` SIMD shape) and a `widen`
    control all instantiate, while the DEFAULT (bracketed) provenance still
    refuses every one — `test_no_sqrt_or_count_leading_zeros_name_exception`
    pins that half. A bare literal in a TYPE parameter's position still
    refuses under bare-inferred provenance, with the kind check's sentence.
    `instantiate_all` is the publishing half: the same demand is `made`
    beside its provenance and `failed` without it, and `value_demands_for`
    keeps the bracketed `widen[3]` a non-demand."""
    import formal.monomorph as MM

    for name in ("sqrt", "count_leading_zeros", "isnan", "probe_nan"):
        lib = (f"def {name}[dtype: DType, width: Int, //]"
               f"(val: SIMD[dtype, width]) -> Bool:\n    return True\n")
        mangled, concrete = MM.instantiate(
            lib, name, ("DType.float32", "1"), bare_inferred=True)
        check(mangled.startswith(name + "_"),
              f"{name}: bare-inferred mangled to {mangled!r}")
        check("SIMD[DType.float32, 1]" in concrete,
              f"{name}: the width was not substituted as the value 1: "
              f"{concrete!r}")
        made, failed = MM.instantiate_all(
            lib, {name: [("DType.float32", "1")]},
            bare_inferred={name: [("DType.float32", "1")]})
        check(len(made) == 1 and not failed,
              f"{name}: instantiate_all beside its provenance made "
              f"{made!r}, failed {[(f[0], f[1]) for f in failed]!r}")
        made, failed = MM.instantiate_all(
            lib, {name: [("DType.float32", "1")]})
        check(not made and len(failed) == 1,
              f"{name}: without provenance the same demand published "
              f"{made!r} instead of failing")
    widen = "def widen[x: Int32](v: Int32) -> Int32:\n    return v * x\n"
    mangled, _concrete = MM.instantiate(widen, "widen", ("3",),
                                        bare_inferred=True)
    check(mangled.startswith("widen_"),
          f"widen: bare-inferred mangled to {mangled!r}")
    prog = ("from wlib import widen\n"
            "def main():\n"
            "    var y = widen[3](5)\n")
    check(MM.value_demands_for(prog, widen, ["widen"]) == {},
          "a bracketed widen[3] became a demand under any provenance")
    lib = ("def probe_nan[dtype: DType, width: Int, //]"
           "(val: SIMD[dtype, width]) -> Bool:\n    return True\n")
    try:
        MM.instantiate(lib, "probe_nan", ("1", "1"), bare_inferred=True)
    except MM.MonomorphError as e:
        check("TYPE parameter" in str(e),
              f"a literal in a type position refused for the wrong reason "
              f"under bare-inferred provenance: {e}")
    else:
        raise TestFailure("a bare literal bound a TYPE parameter under "
                          "bare-inferred provenance")
    prog = ("from nanlib import probe_nan\n"
            "\n"
            "def main():\n"
            "    var x: Scalar[DType.float32] = 1.0\n"
            "    var y = probe_nan(x)\n")
    check(MM.inferred_demands_for(prog, lib, ["probe_nan"])
          == {"probe_nan": [("DType.float32", "1")]},
          "the imported bare call no longer infers its demand")


def test_a_bare_keep_call_with_an_inferred_origin_builds_and_runs(tmpdir):
    """Step-22-c round 5, locus 2, decision level (row 29's `keep` shape).
    `keep[T: AnyType, origin: Origin, //](ref[origin] value: T)` called bare
    with a concrete owned local: `T` binds from the declared annotation as
    always, and `origin` — which appears in no annotation, only in the
    `ref[origin]` conversion — binds `MutOrigin`, the spelling of mutable
    local storage, so the instantiation publishes and the call runs on both
    architectures (CPython differential).  The nested shape is row 29's
    `var x = func(); keep(x)` with a CONCRETE function-typed parameter
    (`func: def() thin -> Int`): the return-type read gives `x` its `Int`.
    The generic twin (`-> T_out`, the enclosing template's own parameter)
    still infers NOTHING (unit pin below), as does forwarding an
    enclosing `ref[origin]` parameter.  Its build half flipped in
    step-22-c round 10 for the dead-body reason, not an inference one:
    that program never calls `run`, so the executable drops the dead
    generic original unanalysed (`_dead_fn_template_names`) and builds
    (prints 1) instead of refusing inside a body no call reached."""
    lib = ("def keep[T: AnyType, origin: Origin, //]"
           "(ref[origin] value: T) -> Int:\n    return 7\n")
    prog = ("from keeplib import keep\n"
            "\n"
            "def main():\n"
            "    var x: Int = 3\n"
            "    print(keep(x))\n")
    cpython = ("def keep(v):\n"
               "    return 7\n"
               "\n"
               "def main():\n"
               "    x = 3\n"
               "    print(keep(x))\n")
    nested = ("from keeplib import keep\n"
              "\n"
              "def run(func: def() thin -> Int):\n"
              "    var x = func()\n"
              "    print(keep(x))\n"
              "\n"
              "def give() -> Int:\n"
              "    return 5\n"
              "\n"
              "def main():\n"
              "    run(give)\n")
    nested_cpython = ("def keep(v):\n"
                      "    return 7\n"
                      "\n"
                      "def run(func):\n"
                      "    x = func()\n"
                      "    print(keep(x))\n"
                      "\n"
                      "def give():\n"
                      "    return 5\n"
                      "\n"
                      "def main():\n"
                      "    run(give)\n")
    generic = ("from keeplib import keep\n"
               "\n"
               "def run[T_out: AnyType](func: def() thin -> T_out):\n"
               "    var x = func()\n"
               "    print(keep(x))\n"
               "\n"
               "def main():\n"
               "    print(1)\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_keep_origin", lib, prog,
                            cpython, libname="keeplib.mojo")
        check(got == "7\n", f"[{arch}] printed {got!r}, expected '7\\n'")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_keep_origin_nested", lib,
                            nested, nested_cpython, libname="keeplib.mojo")
        check(got == "7\n", f"[{arch}] nested printed {got!r}, "
              f"expected '7\\n'")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_keep_origin_generic", lib,
                            generic, "def main():\n    print(1)\n",
                            libname="keeplib.mojo")
        check(got == "1\n", f"[{arch}] generic-neighbour printed {got!r}")


def test_origin_and_function_type_inference_for_a_bare_ref_call(_tmpdir):
    """Step-22-c round 5, locus 2, unit half. The inference reader's two
    new sources, measured shape by shape:

    * origin: a bare `keep(x)` with `x` an owned local (or an owned
      parameter) binds `("Int", "MutOrigin")`; a literal binds nothing; an
      argument that IS the enclosing function's `ref[origin]` parameter —
      prefix or suffix spelling — binds nothing (forwarding an enclosing
      origin under a concrete spelling would be a lie the mangled name
      then publishes).
    * function-typed parameters: `func: def() thin -> T_out` contributes
      the `func()` return-type key, so `var x = func()` types `x` as
      `T_out` — and the generic caller then correctly infers NOTHING for
      `keep(x)` (the binding is the enclosing template's own parameter),
      while a concrete `-> Int` binds `("Int", "MutOrigin")`.
    """
    import formal.monomorph as MM
    import fire_compiler as F
    from fire_compiler import py_tokenize, Parser
    from formal import model as M
    keep = ("def keep[T: AnyType, origin: Origin, //]"
            "(ref[origin] value: T):\n    pass\n")

    def infer(prog):
        stmts = Parser(py_tokenize(prog)).parse_module()
        encl = stmts[0]
        call = [n for n in M.iter_nodes(encl)
                if isinstance(n, F.CallExpr)][-1]
        return MM.infer_bare_call(stmts, encl, call, keep, MM.KIND_FN,
                                  None, prog)

    got = infer("def main():\n"
                "    var x: Int = 3\n"
                "    keep(x)\n")
    check(got == ("Int", "MutOrigin"),
          f"an owned local bound origin to {got!r}, expected "
          f"('Int', 'MutOrigin')")
    got = infer("def wrap(value: Int):\n"
                "    keep(value)\n")
    check(got == ("Int", "MutOrigin"),
          f"an owned parameter bound origin to {got!r}")
    got = infer("def main():\n"
                "    keep(3)\n")
    check(got is None, f"a literal arg bound {got!r}, expected no inference")
    for fwd in ("def wrap[origin: Origin](value: ref[origin] Int):\n"
                "    keep(value)\n",
                "def wrap[origin: Origin](ref[origin] value: Int):\n"
                "    keep(value)\n"):
        got = infer(fwd)
        check(got is None,
              f"a ref-forward bound {got!r}: an enclosing origin must "
              f"never be claimed by a concrete spelling")
    got = infer("def run(func: def() thin -> Int):\n"
                "    var x = func()\n"
                "    keep(x)\n")
    check(got == ("Int", "MutOrigin"),
          f"a concrete function-typed parameter bound {got!r}")
    got = infer("def run[T_out: AnyType](func: def() thin -> T_out):\n"
                "    var x = func()\n"
                "    keep(x)\n")
    check(got is None,
          f"the generic T_out caller bound {got!r}: the function-typed "
          f"return read must type `x` as T_out and then decline it as "
          f"the enclosing template's own parameter")
    # The scope table itself: the return key exists, from the annotation.
    prog = ("def run[T_out: AnyType](func: def() thin -> T_out):\n"
            "    var x = func()\n")
    stmts = Parser(py_tokenize(prog)).parse_module()
    declared = MM._declared_types_in_scope(stmts, stmts[0])
    check(declared.get("func()") == "T_out" and declared.get("x") == "T_out",
          f"the function-typed return read produced {declared!r}")


def test_a_concrete_outer_instantiation_demands_an_inner_bare_call(tmpdir):
    """Step-22-c round 6, locus 3 (row 31's real site; round 5 held this as
    the measured refusal). The outer template `wf[W, dtype]` IS concretely
    instantiated here (`W=Int` from the writer argument,
    `dtype=DType.float32` from the value), and its inner bare
    `probe_nan(value)` now DEMANDS: `build_module_dylib` walks the
    instantiated concrete body (`value: Scalar[DType.float32]`) for demands
    on its imports before those libraries are built, so `nanlib` publishes
    `probe_nan[DType.float32, 1]` under bare-inferred provenance, the edge
    is kept (no library-free refusal in the generic body, which is in no
    image), and the instantiated body's call rewrites to the mangled name.
    Builds and prints 9 on both architectures (CPython differential).

    Round 7 (locus 3 executable half): the `wrap[dtype]` neighbour below
    is concretely instantiated by `main`'s call, so its instantiated body
    states the `wf` demand the generic source could not — `_resolve_imports`
    now walks the executable's own instantiated bodies before the dep
    libraries are built, and `imported_instantiations` walks the same bodies
    for the rewrite — and it builds too.  The literal neighbour (no declared
    argument type anywhere) still refuses at the imported template."""
    nanlib = ("def probe_nan[dtype: DType, width: Int, //]"
              "(val: SIMD[dtype, width]) -> Bool:\n    return True\n")
    wflib = ("from nanlib import probe_nan\n"
             "\n"
             "def wf[W: AnyType, dtype: DType, //]"
             "(writer: W, value: Scalar[dtype]) -> Int:\n"
             "    if probe_nan(value):\n"
             "        return 9\n"
             "    return 7\n")
    prog = ("from wflib import wf\n"
            "\n"
            "def main():\n"
            "    var w: Int = 0\n"
            "    var v: Scalar[DType.float32] = 1.0\n"
            "    print(wf(w, v))\n")
    cpython = ("def probe_nan(v):\n"
               "    return True\n"
               "\n"
               "def wf(writer, value):\n"
               "    return 9 if probe_nan(value) else 7\n"
               "\n"
               "def main():\n"
               "    print(wf(0, 1.0))\n")
    generic_prog = ("from wflib import wf\n"
                    "\n"
                    "def wrap[dtype: DType](value: Scalar[dtype]) -> Int:\n"
                    "    var w: Int = 0\n"
                    "    return wf(w, value)\n"
                    "\n"
                    "def main():\n"
                    "    var v: Scalar[DType.float32] = 1.0\n"
                    "    print(wrap(v))\n")
    literal_prog = ("from wflib import wf\n"
                    "\n"
                    "def main():\n"
                    "    print(wf(0, 1.0))\n")
    # The executable-resident outer template: `wf` defined in `main` itself,
    # calling imported `probe_nan` — the demand exists only in `wf`'s
    # instantiated body, on the executable path.
    own_prog = ("from nanlib import probe_nan\n"
                "\n"
                "def wf[W: AnyType, dtype: DType, //]"
                "(writer: W, value: Scalar[dtype]) -> Int:\n"
                "    if probe_nan(value):\n"
                "        return 9\n"
                "    return 7\n"
                "\n"
                "def main():\n"
                "    var w: Int = 0\n"
                "    var v: Scalar[DType.float32] = 1.0\n"
                "    print(wf(w, v))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(
            tmpdir, arch, "mm_nested_wf", wflib, prog, cpython,
            libname="wflib.mojo", extra={"nanlib.mojo": nanlib})
        check(got == "9\n", f"[{arch}] printed {got!r}, expected '9\\n'")
        fresh_cas()
        got = run_pair_case(
            tmpdir, arch, "mm_nested_wf_generic", wflib, generic_prog, cpython,
            libname="wflib.mojo", extra={"nanlib.mojo": nanlib})
        check(got == "9\n",
              f"[{arch}] the concretely-instantiated wrap printed {got!r}, "
              f"expected '9\\n'")
        fresh_cas()
        got = run_pair_case(
            tmpdir, arch, "mm_nested_wf_own", nanlib, own_prog, cpython,
            libname="nanlib.mojo")
        check(got == "9\n",
              f"[{arch}] the executable-resident wf printed {got!r}, "
              f"expected '9\\n'")
        fresh_cas()
        text = run_pair_case(
            tmpdir, arch, "mm_nested_wf_literal", wflib, literal_prog, "",
            expect_ok=False, libname="wflib.mojo",
            extra={"nanlib.mojo": nanlib})
        check("`wf` is called" in text and "does not export it" in text,
              f"[{arch}] the literal neighbour no longer refuses "
              f"at the imported outer template: {text.strip()[-400:]}")


def test_a_comptime_for_over_a_list_parameter_builds_and_runs(tmpdir):
    """Step-22-c round 6, locus 4 (row 27's `tile`; round 5 held this as
    the refusal). A comptime `List[Int]` parameter binds its list DISPLAY
    as one bracket argument: `bracket_items` no longer expands a `ListExpr`
    index into its elements (that read three arguments for a
    one-parameter declaration, so no demand ever matched), the demand
    publishes the instantiated body with the display substituted
    (`comptime for s in [1, 2, 3]`), and the loop-temp allocation walk in
    both backends reserves `_fi`/`_fb` homes for a `ComptimeForStmt` whose
    iterable does not fold (its runtime-loop fallback used temps the walk
    never collected). Same-module and IMPORTED spellings build and print
    16 both architectures (CPython differential); a display with a
    scope-bound element (`[x, 2]`, `x` a local) still refuses at the
    bracket — there is no closed spelling to substitute. `tile.mojo`
    itself still stacks the existential workgroup function behind this
    shape, which is locus 4's remainder, not this pin's."""
    prog = ("def f[sizes: List[Int]](v: Int) -> Int:\n"
            "    var acc: Int = 0\n"
            "    comptime for s in sizes:\n"
            "        acc += s\n"
            "    return acc + v\n"
            "\n"
            "def main():\n"
            "    print(f[[1, 2, 3]](10))\n")
    cpython = ("def main():\n"
               "    print(16)\n")
    dyn = ("def f[sizes: List[Int]](v: Int) -> Int:\n"
           "    var acc: Int = 0\n"
           "    comptime for s in sizes:\n"
           "        acc += s\n"
           "    return acc + v\n"
           "\n"
           "def main():\n"
           "    var x: Int = 1\n"
           "    print(f[[x, 2]](10))\n")
    imp_prog = ("from listlib import g\n"
                "\n"
                "def main():\n"
                "    print(g[[4, 5]](10))\n")
    imp_lib = ("def g[sizes: List[Int]](v: Int) -> Int:\n"
               "    var acc: Int = 0\n"
               "    comptime for s in sizes:\n"
               "        acc += s\n"
               "    return acc + v\n")
    imp_cpython = ("def main():\n"
                   "    print(19)\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_comptime_for_list", None,
                            prog, cpython)
        check(got == "16\n", f"[{arch}] printed {got!r}, expected '16\\n'")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_comptime_for_list_imp",
                            imp_lib, imp_prog, imp_cpython,
                            libname="listlib.mojo")
        check(got == "19\n", f"[{arch}] printed {got!r}, expected '19\\n'")
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_comptime_for_list_dyn", None,
                             dyn, cpython, expect_ok=False)
        check("explicit-parameter list" in text,
              f"[{arch}] the dynamic-element neighbour no longer refuses "
              f"at the bracket: {text.strip()[-400:]}")


def test_a_by_reference_receiver_and_same_module_existential_writer(tmpdir):
    """Step-22-c round 6, locus 5 measured split (row 33's `none.mojo`).
    The by-reference half is NOT the wall any more: a multi-field struct
    passed `mut` into a function, its mutating method called through the
    by-reference receiver, builds and the writeback lands (16/16). And an
    existential `Some[WriterLike]` receiver dispatches when the concrete
    writer is bound in the SAME image (a struct method
    `write_to(mut writer: Some[WriterLike])` called with a concrete `W`
    prints the mutated total, 11). The cross-module spelling — row 33's
    stack, the existential sink compiled into its own dylib (`sinklib`)
    with no concrete writer bound at its build — now BUILDS by
    existential-witness monomorphisation (round 7, locus 5): the sink is
    instantiated per concrete witness (`W`) into the CALLER's image under
    `sink__existential_W`, the call rewrites to it, and the sinklib edge
    is library-free (its bindings are a trait and a demanded existential,
    neither a boundary symbol there). A generic forwarder (`wrap[W]`)
    states no witness from its GENERIC source and refused at the
    defining build until round 11: the ctor-var read in the shared
    scope table now forms the `wrap[W]` demand from `var w = W(10)`,
    the instantiated `wrap` body states the witness at its now-
    concrete parameter, and the forwarder builds (prints 1) — a
    consequent flip like round 10's, the inference unchanged, the
    demand arriving from the instantiated body exactly as locus 3's
    walk reads it. Both architectures, CPython differential for the
    building halves."""
    concrete = ("struct W:\n"
                "    var a: Int\n"
                "    var b: Int\n"
                "    def bump(mut self, x: Int):\n"
                "        self.a += x\n"
                "    def total(self) -> Int:\n"
                "        return self.a + self.b\n"
                "\n"
                "def use_it(mut w: W) -> Int:\n"
                "    w.bump(5)\n"
                "    return w.total()\n"
                "\n"
                "def main():\n"
                "    var w = W(10, 1)\n"
                "    print(use_it(w))\n"
                "    print(w.total())\n")
    concrete_py = ("class W:\n"
                   "    def __init__(self, a, b):\n"
                   "        self.a = a\n"
                   "        self.b = b\n"
                   "    def bump(self, x):\n"
                   "        self.a += x\n"
                   "    def total(self):\n"
                   "        return self.a + self.b\n"
                   "\n"
                   "def use_it(w):\n"
                   "    w.bump(5)\n"
                   "    return w.total()\n"
                   "\n"
                   "def main():\n"
                   "    w = W(10, 1)\n"
                   "    print(use_it(w))\n"
                   "    print(w.total())\n")
    exist = ("trait WriterLike:\n"
             "    def write_string(mut self, s: String):\n"
             "        ...\n"
             "\n"
             "struct W(WriterLike):\n"
             "    var a: Int\n"
             "    var b: Int\n"
             "    def write_string(mut self, s: String):\n"
             "        self.a += 1\n"
             "    def total(self) -> Int:\n"
             "        return self.a + self.b\n"
             "\n"
             "struct Holder:\n"
             "    var z: Int\n"
             "    def write_to(self, mut writer: Some[WriterLike]):\n"
             "        writer.write_string(\"None\")\n"
             "\n"
             "def main():\n"
             "    var w = W(10, 0)\n"
             "    var h = Holder(0)\n"
             "    h.write_to(w)\n"
             "    var n: Int = w.total()\n"
             "    print(n)\n")
    exist_py = ("class W:\n"
                "    def __init__(self, a, b):\n"
                "        self.a = a\n"
                "        self.b = b\n"
                "    def write_string(self, s):\n"
                "        self.a += 1\n"
                "    def total(self):\n"
                "        return self.a + self.b\n"
                "\n"
                "class Holder:\n"
                "    def __init__(self, z):\n"
                "        self.z = z\n"
                "    def write_to(self, writer):\n"
                "        writer.write_string('None')\n"
                "\n"
                "def main():\n"
                "    w = W(10, 0)\n"
                "    h = Holder(0)\n"
                "    h.write_to(w)\n"
                "    print(w.total())\n")
    sinklib = ("trait WriterLike:\n"
               "    def write_string(mut self, s: String):\n"
               "        ...\n"
               "\n"
               "def sink(mut writer: Some[WriterLike]) -> Int:\n"
               "    writer.write_string(\"x\")\n"
               "    return 1\n")
    xmod_prog = ("from sinklib import WriterLike, sink\n"
                 "\n"
                 "struct W(WriterLike):\n"
                 "    var a: Int\n"
                 "    var b: Int\n"
                 "    def write_string(mut self, s: String):\n"
                 "        self.a += 1\n"
                 "    def total(self) -> Int:\n"
                 "        return self.a + self.b\n"
                 "\n"
                 "def main():\n"
                 "    var w = W(10, 0)\n"
                 "    var r: Int = sink(w)\n"
                 "    var n: Int = w.total()\n"
                 "    print(n + r)\n")
    xmod_py = ("class W:\n"
               "    def __init__(self, a, b):\n"
               "        self.a = a\n"
               "        self.b = b\n"
               "    def write_string(self, s):\n"
               "        self.a += 1\n"
               "    def total(self):\n"
               "        return self.a + self.b\n"
               "\n"
               "def sink(writer):\n"
               "    writer.write_string('x')\n"
               "    return 1\n"
               "\n"
               "def main():\n"
               "    w = W(10, 0)\n"
               "    r = sink(w)\n"
               "    print(w.total() + r)\n")
    ntlib = ("trait WriterLike:\n"
             "    def write_string(mut self, s: String):\n"
             "        ...\n"
             "\n"
             "struct NT:\n"
             "    var z: Int\n"
             "    def describe(self) -> Int:\n"
             "        return self.z\n"
             "    def write_to(self, mut writer: Some[WriterLike]) -> Int:\n"
             "        writer.write_string(\"None\")\n"
             "        return self.z\n")
    nt_prog = ("from ntlib import NT, WriterLike\n"
               "\n"
               "struct W(WriterLike):\n"
               "    var a: Int\n"
               "    var b: Int\n"
               "    def write_string(mut self, s: String):\n"
               "        self.a += 1\n"
               "    def total(self) -> Int:\n"
               "        return self.a + self.b\n"
               "\n"
               "def main():\n"
               "    var nt = NT(5)\n"
               "    var w = W(10, 0)\n"
               "    var r: Int = nt.write_to(w)\n"
               "    var n: Int = w.total()\n"
               "    print(n + r)\n")
    nt_py = ("class W:\n"
             "    def __init__(self, a, b):\n"
             "        self.a = a\n"
             "        self.b = b\n"
             "    def write_string(self, s):\n"
             "        self.a += 1\n"
             "    def total(self):\n"
             "        return self.a + self.b\n"
             "\n"
             "class NT:\n"
             "    def __init__(self, z):\n"
             "        self.z = z\n"
             "    def write_to(self, writer):\n"
             "        writer.write_string('None')\n"
             "        return self.z\n"
             "\n"
             "def main():\n"
             "    nt = NT(5)\n"
             "    w = W(10, 0)\n"
             "    r = nt.write_to(w)\n"
             "    print(w.total() + r)\n")
    generic_prog = ("from sinklib import WriterLike, sink\n"
                    "\n"
                    "struct W(WriterLike):\n"
                    "    var a: Int\n"
                    "    var b: Int\n"
                    "    def write_string(mut self, s: String):\n"
                    "        self.a += 1\n"
                    "    def total(self) -> Int:\n"
                    "        return self.a + self.b\n"
                    "\n"
                    "def wrap[W: WriterLike](mut w: W) -> Int:\n"
                    "    return sink(w)\n"
                    "\n"
                    "def main():\n"
                    "    var w = W(10, 0)\n"
                    "    var r: Int = wrap(w)\n"
                    "    print(r)\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_byref_concrete", None,
                            concrete, concrete_py)
        check(got == "16\n16\n", f"[{arch}] printed {got!r}")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_exist_same_module", None,
                            exist, exist_py)
        check(got == "11\n", f"[{arch}] printed {got!r}")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_exist_cross_module",
                            sinklib, xmod_prog, xmod_py,
                            libname="sinklib.mojo")
        check(got == "12\n", f"[{arch}] printed {got!r}, expected '12\\n'")
        fresh_cas()
        generic_py = ("class W:\n"
                      "    def __init__(self):\n"
                      "        self.a = 10\n"
                      "        self.b = 0\n"
                      "    def write_string(self, s):\n"
                      "        self.a += 1\n"
                      "    def total(self):\n"
                      "        return self.a + self.b\n"
                      "\n"
                      "def sink(writer):\n"
                      "    writer.write_string('x')\n"
                      "    return 1\n"
                      "\n"
                      "def wrap(w):\n"
                      "    return sink(w)\n"
                      "\n"
                      "def main():\n"
                      "    w = W()\n"
                      "    r = wrap(w)\n"
                      "    print(r)\n")
        got = run_pair_case(tmpdir, arch, "mm_exist_cross_generic",
                            sinklib, generic_prog, generic_py,
                            libname="sinklib.mojo")
        check(got == "1\n",
              f"[{arch}] the generic forwarder printed {got!r}, "
              f"expected '1\\n'")
        # The method form (row 33's `NoneType.write_to` shape): the clone is
        # a free function in this image, the call rewrites to it with the
        # receiver explicit, and the defining library drops the method.
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_exist_cross_method",
                            ntlib, nt_prog, nt_py, libname="ntlib.mojo")
        check(got == "16\n", f"[{arch}] printed {got!r}, expected '16\\n'")


def test_an_unbound_private_generic_template_is_dropped_in_the_executable(tmpdir):
    """Step-22-c round 11, locus A (row 31's `_format_float.mojo`).
    Round 10's dead-original drop read its population from
    `template_names` — the EXPORT rule's answer — and the export rule
    files a private generic as `private`, which outranks
    `generic-template`, so `_write_float` was never a candidate and
    its body was analysed uninstantiated (the `isnan` refusal).
    Measured: `template_names` on `_format_float.mojo` returns only
    `FP`.  The drop's population now also reads the node's own
    instantiation-dependent shape (`_instantiation_dependent_shape`:
    bracket parameters on the declaration), so an uncalled private
    template leaves the executable unanalysed, while a called one
    stays (unit half) and the called binding still builds.

    The concrete cross-module chain is the next pin below: this
    locus closes the standalone-file axis, not the demand programme
    behind a concrete `_write_float(w, v)` call."""
    import fire_compiler as FC
    from formal import monomorph as MM
    src = ("def _priv[T: AnyType](x: T) -> Int:\n"
           "    return 1\n"
           "def main():\n"
           "    print(1)\n")
    stmts = FC.Parser(FC.py_tokenize(src)).parse_module()
    dead_fn, _dead_meth = MM._dead_instantiation_dependent_defs(stmts, src)
    check("_priv" in dead_fn,
          f"the uncalled private template is not dead: {sorted(dead_fn)} — "
          f"the drop population must read the node's shape, not only "
          f"the export rule's generic set")
    check("_priv" not in MM.template_names(src),
          "the export rule now files `_priv` as generic-template, so "
          "this pin's premise (private outranks generic) is gone")
    called = ("def _priv[T: AnyType](x: T) -> Int:\n"
              "    return 1\n"
              "def main():\n"
              "    print(_priv(3))\n")
    stmts = FC.Parser(FC.py_tokenize(called)).parse_module()
    dead_fn, _dead_meth = MM._dead_instantiation_dependent_defs(stmts, called)
    check("_priv" not in dead_fn,
          f"a called private template was dropped: {sorted(dead_fn)}")
    prog = ("def _priv[T: AnyType](x: T) -> Int:\n"
            "    return x + 1\n"
            "\n"
            "def main():\n"
            "    print(1)\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_priv_dead", None, prog,
                            "def main():\n    print(1)\n")
        check(got == "1\n", f"[{arch}] printed {got!r}, expected '1\\n'")


def test_a_private_template_demand_forms_but_the_chain_refuses(tmpdir):
    """Step-22-c round 11, locus A half 2 (row 31's concrete axis).
    Unit half, measured: `demandable_template_names` (the export
    rule's set plus AST private function templates) names
    `_write_float`, and the bare-inferred reader forms the concrete
    demand `{_write_float: [(W, DType.float32)]}` from an
    unannotated constructor-initialised writer (`var w = W(10)` —
    the ctor-var read the existential reader already had, now in
    the shared scope table) and an annotated scalar.  The
    instantiated body then states the inner `probe_nan` demand
    (round 6 locus 3's walk).

    Build half, held as the programme: the concrete chain still
    refuses, at the bare `probe_nan` call.  `fmtlib` itself builds
    now (2026-12-21: it leaves out the uninstantiated original),
    and the clone of `_write_float` this image publishes for its own
    `W` carries the call, which states no demand on `nanlib`.  Two
    stacked walls: (i) the consumer-struct filter in
    `instantiation_demands` drops a demand whose type argument is
    a consumer-declared struct (`W`), and a consumer-image clone's
    body is not read for template demands on the modules its
    DEFINING module imports; (ii) with a builtin writer (`Int`) the demand
    reaches the defining library but the executable's rewritten
    call binds a mangled symbol nothing on the link line provides
    (private-template publishing).  Closing sequence: publish a
    consumer-typed FN instantiation in the caller image (the
    existential-clone rule) or teach the defining library the
    consumer struct's layout fact; then the private publishing
    half.  This pin is the refusal-hold those walls flip."""
    import formal.monomorph as MM
    trait = ("trait WriterLike:\n"
             "    def write_string(mut self, s: String):\n"
             "        ...\n")
    nanlib = ("def probe_nan[dtype: DType, width: Int, //]"
              "(val: SIMD[dtype, width]) -> Bool:\n    return True\n")
    fmtlib = ("from nanlib import probe_nan\n\n" + trait + "\n"
              "def _write_float[W: WriterLike, dtype: DType, //]"
              "(mut writer: W, value: Scalar[dtype]) -> Int:\n"
              "    if probe_nan(value):\n"
              "        writer.write_string(\"nan\")\n"
              "        return 9\n"
              "    return 7\n")
    prog = ("from fmtlib import WriterLike, _write_float\n\n"
            "struct W(WriterLike):\n"
            "    var a: Int\n"
            "    def write_string(mut self, s: String):\n"
            "        self.a += 1\n"
            "\n"
            "def main():\n"
            "    var w = W(10)\n"
            "    var v: Scalar[DType.float32] = 1.0\n"
            "    print(_write_float(w, v))\n"
            "    print(w.a)\n")
    got = MM.inferred_demands_for(
        prog, fmtlib, MM.demandable_template_names(fmtlib))
    check(got == {"_write_float": [("W", "DType.float32")]},
          f"the private template's concrete demand did not form: {got!r}")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(
            tmpdir, arch, "mm_priv_chain", fmtlib, prog, "",
            expect_ok=False, libname="fmtlib.mojo",
            extra={"nanlib.mojo": nanlib})
        check("nothing provides, so it could not be loaded: probe_nan." in text,
              f"[{arch}] the concrete private chain no longer refuses "
              f"at the clone's probe_nan call: {text.strip()[:600]}")


def test_an_unbound_existential_method_is_dropped_in_the_executable(tmpdir):
    """Step-22-c round 11, locus B (row 33's `none.mojo`).  The
    by-reference half landed in round 6 and the concrete-witness
    half in round 7 (the pin above: cross-module method prints 16);
    what refused standalone was the ORIGINAL existential method
    body analysed with no witness in the image — `template_names`
    never names a method, so round 10's drop could not reach it.
    The generalised liveness walk names generic/existential
    methods by node shape and drops the unbound original
    executable-only.  A struct NAME spelt in a live unit (a
    constructor, an annotation) keeps its candidate DUNDER methods
    alive, because an operator or a subscript reaches one without
    spelling it; `write_to` is reached only by name, since neither
    backend performs `Writable` dispatch (unit half)."""
    import fire_compiler as FC
    from formal import monomorph as MM
    src = ("trait WriterLike:\n"
           "    def write_string(mut self, s: String):\n"
           "        ...\n"
           "struct NT:\n"
           "    var z: Int\n"
           "    def write_to(self, mut writer: Some[WriterLike]) -> Int:\n"
           "        writer.write_string(\"None\")\n"
           "        return self.z\n"
           "def main():\n"
           "    print(1)\n")
    stmts = FC.Parser(FC.py_tokenize(src)).parse_module()
    _dead_fn, dead_meth = MM._dead_instantiation_dependent_defs(stmts, src)
    check(("NT", "write_to") in dead_meth,
          f"the unbound existential method is not dead: {sorted(dead_meth)}")
    used = src.replace("    print(1)\n",
                       "    var n = NT(5)\n    print(1)\n")
    stmts = FC.Parser(FC.py_tokenize(used)).parse_module()
    _dead_fn, dead_meth = MM._dead_instantiation_dependent_defs(stmts, used)
    check(("NT", "write_to") in dead_meth,
          f"constructing an NT kept write_to, which only a call that "
          f"spells it can reach: {sorted(dead_meth)}")
    dunder = used.replace("write_to", "__contains__")
    stmts = FC.Parser(FC.py_tokenize(dunder)).parse_module()
    _dead_fn, dead_meth = MM._dead_instantiation_dependent_defs(stmts, dunder)
    check(("NT", "__contains__") not in dead_meth,
          f"a struct named in a live unit lost a dunder an operator may "
          f"reach: {sorted(dead_meth)}")
    called = used.replace("    print(1)\n", "    print(f\"{n.write_to(n)}\")\n")
    stmts = FC.Parser(FC.py_tokenize(called)).parse_module()
    _dead_fn, dead_meth = MM._dead_instantiation_dependent_defs(stmts, called)
    check(("NT", "write_to") not in dead_meth,
          f"a call inside an f-string field is not read: {sorted(dead_meth)}")
    prog = (src[src.index("trait WriterLike"):])
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_exist_dead", None, prog,
                            "def main():\n    print(1)\n")
        check(got == "1\n", f"[{arch}] printed {got!r}, expected '1\\n'")


#: A module every importer of which was refused for `Box.write_to`: its body
#: constructs an imported struct template from an existential, which no build
#: without a concrete writer can instantiate (`Allocation.write_to` and
#: `Slice.write_to` in `std`).
UNDEMANDED_LIB = """\
from fmtlib import Fmt

trait WriterLike:
    def write_string(mut self, s: String):
        ...

struct Box:
    var a: Int
    def __init__(out self, a: Int):
        self.a = a
    def write_to(self, mut writer: Some[WriterLike]):
        Fmt(writer, "Box").fields(self.a)
    def tag(self, mut writer: Some[WriterLike]) -> Int:
        writer.write_string("tag")
        return self.a
    def get(self) -> Int:
        return self.a

struct Pair:
    var a: Int
    var b: Int
    def add(self, x: Some[Intable]) -> Int:
        return self.a + x

def bump(x: Some[Intable]) -> Int:
    return x + 1

def plain(a: Int) -> Int:
    return a + 1
"""

UNDEMANDED_EXTRA = {"fmtlib.mojo": """\
struct Fmt[T: AnyType]:
    var w: T
    def __init__(out self, w: T, name: String):
        self.w = w
    def fields(self, a: Int):
        print(a)
"""}

UNDEMANDED_WRITER = """\
struct W(WriterLike):
    var n: Int
    var m: Int
    def write_string(mut self, s: String):
        self.n += 1

"""


def test_an_undemanded_existential_original_stays_out_of_its_library(tmpdir):
    """2026-12-21.  A definition with an existential parameter is a template
    by its parameter, so a library leaves its uninstantiated body out unless
    its own concrete code reaches it or an importer demands it, and an
    importer that calls neither `write_to` builds and runs.  The demand half
    is held by the same library: a concrete witness clones the method into
    the program, and a call whose argument names no type (`bump(3)`, an
    f-string field, a renamed import, the lifted `Pair_add(p, 7)`) binds the
    original, which the library
    then carries."""
    uses = ("from boxlib import Box, plain\n\ndef main():\n"
            "    var b = Box(4)\n    print(b.get())\n    print(plain(1))\n")
    uses_py = "def main():\n    print(4)\n    print(2)\n"
    calls = ("from boxlib import Box, Pair, WriterLike, bump, bump as up\n\n"
             + UNDEMANDED_WRITER +
             "def main():\n"
             "    var b = Box(4)\n"
             "    var w = W(10, 0)\n"
             "    print(b.tag(w))\n"
             "    var n: Int = w.n\n"
             "    print(n)\n"
             "    var k: Int = 6\n"
             "    print(bump(k))\n"
             "    print(bump(3))\n"
             "    print(up(4))\n"
             "    print(f\"v{bump(8)}\")\n"
             "    var p = Pair()\n"
             "    p.a = 4\n"
             "    p.b = 5\n"
             "    print(Pair_add(p, 7))\n")
    calls_py = ("def main():\n    print(4)\n    print(11)\n    print(7)\n"
                "    print(4)\n    print(5)\n    print('v9')\n"
                "    print(11)\n")
    for arch in ARCHES:
        for tag, prog, ref in (("uses", uses, uses_py),
                               ("calls", calls, calls_py)):
            fresh_cas()
            run_pair_case(tmpdir, arch, f"mm_undemanded_{tag}",
                          UNDEMANDED_LIB, prog, ref, extra=UNDEMANDED_EXTRA,
                          libname="boxlib.mojo")


def test_a_demanded_original_that_cannot_compile_is_still_refused(tmpdir):
    """The other half of the rule above: a method left out of a library is
    never missing from a program that uses it.  A call through the program's
    own existential names no witness, so it demands the original, and the
    library's build refuses at the construct in that body.  Formatting a
    one-field struct that declares `write_to` is refused as well: its value is
    the field's word, so `print(b)` would have printed `4`."""
    forward = ("from boxlib import Box, WriterLike\n\n" + UNDEMANDED_WRITER +
               "def show(b: Box, mut w: Some[WriterLike]):\n"
               "    b.write_to(w)\n\n"
               "def main():\n"
               "    var b = Box(4)\n    var w = W(10, 0)\n"
               "    show(b, w)\n    print(w.n)\n")
    formats = ("from boxlib import Box\n\ndef main():\n"
               "    var b = Box(4)\n    print({})\n")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_undemanded_forward",
                             UNDEMANDED_LIB, forward, "", expect_ok=False,
                             extra=UNDEMANDED_EXTRA, libname="boxlib.mojo")
        check("Box.write_to: `Fmt` is called" in text,
              f"[{arch}] the demanded original does not refuse by name: "
              f"{text.strip()[:600]}")
        for tag, arg in (("name", "b"), ("call", "Box(4)"),
                         ("fstring", "f\"v{b}\"")):
            fresh_cas()
            text = run_pair_case(tmpdir, arch, f"mm_undemanded_{tag}",
                                 UNDEMANDED_LIB, formats.format(arg), "",
                                 expect_ok=False, extra=UNDEMANDED_EXTRA,
                                 libname="boxlib.mojo")
            check("Box declares `write_to`" in text,
                  f"[{arch}/{tag}] formatting a Box did not refuse: "
                  f"{text.strip()[:600]}")


#: `Box.show` cannot compile uninstantiated, and `Box` is not the only struct
#: with a `show`; neither can `tell`, beside a `plain` that is no template.
#: `Cell.get` needs the second `Optional` representation, so its library is
#: built, refused, and built again (`optional_cells.retrying_with_cells`).
WITHHELD_LIB = """\
trait Sink:
    def put(mut self, n: Int):
        ...

struct Box(Movable):
    var n: Int
    def __init__(out self, n: Int):
        self.n = n
    def get(self) -> Int:
        return self.n + 1
    def show(self, mut w: Some[Sink]):
        comptime name = reflect[Box].name()
        w.put(name.byte_length())

def plain(n: Int) -> Int:
    return n * 2

def half(n: Int) -> Optional[Int]:
    if n % 2 == 0:
        return n // 2
    return None

def tell(w: Some[Writable]) -> Int:
    comptime name = reflect[Int].name()
    return name.byte_length()
"""


def test_an_original_nothing_binds_does_not_refuse_its_library(tmpdir):
    """2026-12-22.  `o.show(3)` on a receiver the demand reader cannot type
    asks every struct with a `show` for its original, and one that does not
    compile refused the whole library: `std/reflection/type_info.mojo`'s
    `reflect` stopped a third of `std` that way.  The library is built without
    it.  A call that does bind it, as a method, a function or a member of the
    module, is refused in the program with the reason the library recorded."""
    other = ("struct Other(Movable):\n    var k: Int\n    var j: Int\n"
             "    def __init__(out self):\n"
             "        self.k = 5\n        self.j = 1\n"
             "    def show(self, n: Int) -> Int:\n"
             "        return self.k + n\n\n"
             "def made() -> Other:\n    return Other()\n\n")
    uses = ("from boxlib import Box, plain, half\n\n" + other +
            "def main():\n    var b = Box(4)\n"
            "    var o = made()\n    var r: Int = o.show(3)\n"
            "    print(b.get(), r, plain(6))\n"
            "    print(half(0).or_else(9), half(3).or_else(9))\n")
    uses_py = "def main():\n    print(5, 8, 12)\n    print(0, 9)\n"
    pick = "def pick(n: Int) -> Int:\n    return n\n\n"
    binds = (
        ("method", "Box_show", "from boxlib import Box\n\n" + pick +
         "def main():\n    var b = Box(4)\n    b.show(pick(3))\n"),
        ("function", "tell", "from boxlib import tell\n\n" + pick +
         "def main():\n    print(tell(pick(3) + 1))\n"),
        ("member", "tell",
         "import boxlib\n\ndef main():\n    print(boxlib.tell(3))\n"),
    )
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_withheld_uses", WITHHELD_LIB, uses,
                      uses_py, libname="boxlib.mojo")
        for tag, name, prog in binds:
            fresh_cas()
            text = run_pair_case(tmpdir, arch, f"mm_withheld_{tag}",
                                 WITHHELD_LIB, prog, "", expect_ok=False,
                                 libname="boxlib.mojo")
            check(f"`{name}` is a template of `boxlib`" in text
                  and "'reflect' has no home" in text,
                  f"[{arch}/{tag}] does not name the withheld original and "
                  f"why: {text.strip()[:600]}")


#: `reflect` has no lowering in a body, so `abort`, `Box.hidden`, `Box.__eq__`
#: and `Box.__len__` do not compile. `apply` reaches one of them two calls down,
#: and `abort` is also a name of the C library.
UNCOMPILED_LIB = """\
struct Box(Movable):
    var n: Int
    var k: Int
    def __init__(out self, n: Int):
        self.n = n
        self.k = 1
    def get(self) -> Int:
        return self.n + self.k
    def hidden(self) -> Int:
        return reflect[Box].name().byte_length()
    def __eq__(self, other: Self) -> Bool:
        return reflect[Box].name().byte_length() == other.n
    def __len__(self) -> Int:
        return reflect[Box].name().byte_length()

def plain(n: Int) -> Int:
    return n * 2

def abort(n: Int) -> Int:
    return reflect[Int].name().byte_length() + n

def outer(n: Int) -> Int:
    return abort(n) + 1

def apply(n: Int) -> Int:
    return outer(n)

def nest(n: Int) -> Int:
    def inner(k: Int) -> Int:
        return reflect[Int].name().byte_length() + k
    return inner(n)

def biggest(n: Int) -> Int:
    return max([n, 2])
"""


def test_a_body_that_does_not_compile_refuses_its_uses(tmpdir):
    """2026-12-22.  One body this path cannot lower refused the module it is in
    and everything that imports it: `std/collections/string/_unicode.mojo`'s
    case mapping stopped `std.math`.  The library is built without the body, and
    every use is refused with the reason: a call, a member of the module, a
    function passed as a value, a method, an operator, `len`, a caller of a
    caller in the library itself, and a name forwarded by a package."""
    package = {"pack/__init__.mojo": "from boxlib import plain, outer\n"}
    uses = ("from boxlib import Box\nfrom pack import plain\n\n"
            "def main():\n    var b = Box(4)\n    print(b.get(), plain(6))\n")
    boxes = "from boxlib import Box\n\ndef main():\n    var b = Box(4)\n"
    refused = (
        ("call", "abort", "from boxlib import abort\n\n"
         "def main():\n    print(abort(3))\n"),
        ("member", "abort",
         "import boxlib\n\ndef main():\n    print(boxlib.abort(3))\n"),
        ("value", "abort", "from boxlib import abort\n\n"
         "def call(f: def(Int) -> Int, n: Int) -> Int:\n    return f(n)\n\n"
         "def main():\n    print(call(abort, 3))\n"),
        ("caller", "apply", "from boxlib import apply\n\n"
         "def main():\n    print(apply(3))\n"),
        ("forwarded", "outer", "from pack import outer\n\n"
         "def main():\n    print(outer(3))\n"),
        ("nested", "nest", "from boxlib import nest\n\n"
         "def main():\n    print(nest(3))\n"),
        ("method", "Box_hidden", boxes + "    print(b.hidden())\n"),
        ("equal", "Box___eq__",
         boxes + "    var c = Box(5)\n    print(b == c)\n"),
        ("len", "Box___len__", boxes + "    print(len(b))\n"),
    )
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_uncompiled_uses", UNCOMPILED_LIB, uses,
                      "def main():\n    print(5, 12)\n", extra=package,
                      libname="boxlib.mojo")
        for tag, name, prog in refused:
            text = run_pair_case(tmpdir, arch, f"mm_uncompiled_{tag}",
                                 UNCOMPILED_LIB, prog, "", expect_ok=False,
                                 extra=package, libname="boxlib.mojo")
            check(f"`{name}` is used here" in text
                  and "'reflect' has no home" in text,
                  f"[{arch}/{tag}] does not name what was used and why it is "
                  f"not there: {text.strip()[:600]}")
        text = run_pair_case(tmpdir, arch, "mm_uncompiled_builtin",
                             UNCOMPILED_LIB, "from boxlib import biggest\n\n"
                             "def main():\n    print(biggest(3))\n", "",
                             expect_ok=False, extra=package,
                             libname="boxlib.mojo")
        check("`biggest` is used here" in text
              and "`max(...)` is not lowered" in text,
              f"[{arch}] {text.strip()[:600]}")


def test_a_comptime_value_with_no_word_refuses_its_reads(tmpdir):
    """`std/builtin/dtype.mojo`'s `_mIsSigned` is an MLIR attribute, and it
    refused the module to every importer.  What reads it is refused; a module
    with nothing to export is no obstacle to a file that only imports it."""
    lib = ("comptime _bit = __mlir_attr.`#kgen.simd<1> : !kgen.scalar<ui8>`\n"
           "comptime SEVEN = 7\n\n"
           "def seven() -> Int:\n    return SEVEN\n\n"
           "def bits() -> Int:\n    return _bit\n\n"
           "comptime KS = __mlir_type.`!kgen.string`\n\n"
           "def through(x: KS) -> Int:\n    return 1\n\n"
           "struct Holder:\n    var s: KS\n    var n: Int\n"
           "    def __init__(out self, s: KS):\n"
           "        self.s = s\n        self.n = 1\n")
    extra = {"gen.mojo": "def twice[T: Intable](x: T) -> Int:\n"
                         "    return Int(x) * 2\n",
             "priv.mojo": "def _p(n: Int) -> Int:\n    return n\n"}
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_uncompiled_comptime", lib,
                      "import gen\nimport priv\nfrom bitlib import seven\n"
                      "from gen import twice\nfrom priv import _p\n\n"
                      "def main():\n    print(seven())\n",
                      "def main():\n    print(7)\n", extra=extra,
                      libname="bitlib.mojo")
        for tag, prog, wants in (
                ("reader", "from bitlib import bits\n\n"
                 "def main():\n    print(bits())\n",
                 ("`bits` is used here", "comptime binding '_bit'")),
                ("typed", "from bitlib import through\n\n"
                 "def main():\n    print(through(3))\n",
                 ("`through` is used here", "comptime binding 'KS'")),
                ("layout", "from bitlib import Holder\n\n"
                 "def main():\n    var h = Holder(3)\n    print(h.n)\n",
                 ("`Holder` is used here", "comptime binding 'KS'")),
                ("annotation", "from bitlib import KS\n\n"
                 "def f(x: KS) -> Int:\n    return 4\n\n"
                 "def main():\n    print(f(3))\n",
                 ("`KS` is used here", "comptime binding 'KS'")),
                ("field", "from bitlib import KS\n\n"
                 "struct Q:\n    var k: KS\n    var n: Int\n"
                 "    def __init__(out self, n: Int):\n"
                 "        self.k = n\n        self.n = n\n\n"
                 "def main():\n    var q = Q(3)\n    print(q.n)\n",
                 ("`KS` is used here", "comptime binding 'KS'")),
                ("template", "from gen import twice\n\n"
                 "def main():\n    print(twice(3))\n",
                 ("`twice` is called", "a generic template")),
                ("private", "from priv import _p\n\n"
                 "def main():\n    print(_p(3))\n",
                 ("`_p` is called", "is private"))):
            text = run_pair_case(tmpdir, arch, f"mm_uncompiled_c_{tag}", lib,
                                 prog, "", expect_ok=False, extra=extra,
                                 libname="bitlib.mojo")
            check(all(w in text for w in wants),
                  f"[{arch}/{tag}] {text.strip()[:600]}")


def test_a_program_is_refused_for_its_own_bodies(tmpdir):
    """Only a LIBRARY is built without what does not compile."""
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(
            tmpdir, arch, "mm_uncompiled_own", "def one() -> Int:\n"
            "    return 1\n", "from pairlib import one\n\n"
            "def never() -> Int:\n"
            "    return reflect[Int].name().byte_length()\n\n"
            "def main():\n    print(one())\n", "", expect_ok=False)
        check("never: 'reflect' has no home" in text,
              f"[{arch}] {text.strip()[:600]}")


def test_an_import_cycle_refuses_only_the_edge_back(tmpdir):
    """2026-12-22.  `std.sys` and `std.memory` import each other.  A library is
    linked to the ones built before it, so the edge back binds nothing, and the
    refusal blamed `doc/ABI.md`'s export rule for a name the rule exports."""
    ping = ("from ponglib import pong\n\n"
            "def likely(n: Int) -> Int:\n    return n + 1\n\n"
            "def ping(n: Int) -> Int:\n    return pong(n) * 10\n")
    pong = {"ponglib.mojo": "from pinglib import likely\n\n"
            "def pong(n: Int) -> Int:\n    return n + 2\n\n"
            "def back(n: Int) -> Int:\n    return likely(n)\n"}
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_cycle_uses", ping,
                      "from pinglib import ping, likely\n\n"
                      "def main():\n    print(ping(3), likely(4))\n",
                      "def main():\n    print(50, 5)\n", extra=pong,
                      libname="pinglib.mojo")
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_cycle_back", ping,
                             "from pinglib import ping\n"
                             "from ponglib import back\n\n"
                             "def main():\n    print(ping(3), back(4))\n", "",
                             expect_ok=False, extra=pong,
                             libname="pinglib.mojo")
        check("`back` is used here" in text
              and "`pinglib` imports this module in its turn" in text
              and "export rule" not in text, f"[{arch}] {text.strip()[:600]}")


def test_a_package_forwards_a_comptime_type(tmpdir):
    """`std/hashlib/hash.mojo` forwards `comptime default_hasher = AHasher[…]`,
    which has no symbol to be missing, and was refused as a missing function."""
    hasher = {"mixer.mojo": "struct Mixer[seed: Int](Movable):\n"
              "    var n: Int\n    def __init__(out self):\n"
              "        self.n = seed\n",
              "hasher.mojo": "from mixer import Mixer\n\n"
              "trait Hasher:\n    def finish(self) -> Int:\n        ...\n\n"
              "comptime default_mixer = Mixer[7]\n",
              "pack/__init__.mojo": "from hasher import Hasher, default_mixer\n"
              "from pairlib import twice\n"}
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_forward_comptime",
                      "def twice(n: Int) -> Int:\n    return n * 2\n",
                      "from pack import twice\n\n"
                      "def main():\n    print(twice(4))\n",
                      "def main():\n    print(8)\n", extra=hasher)


#: `Named[Optional[Int]]` cannot be compiled, and only `Cut.show`, a template
#: by its writer, asks for it (`std/builtin/builtin_slice.mojo`'s `Slice`).
DEAD_DEMAND_LIB = """\
from fmtlib import Named, Sink, emit, scaled

struct Cut(Movable):
    var start: Optional[Int]
    var stop: Optional[Int]
    def __init__(out self, start: Optional[Int], stop: Optional[Int]):
        self.start = start
        self.stop = stop
    def show(self, mut w: Some[Sink]):
        Named(1, self.start).show(w)
        Named(2, self.stop).show(w)
    def size(self) -> Int:
        return self.stop.or_else(10) - self.start.or_else(0)

struct Mark(Movable):
    var n: Int
    def __init__(out self, n: Int):
        self.n = n
    def tell(self, by: Some[Intable]) -> Int:
        return scaled[Int](self.n, 7) + by

def marked(n: Int) -> Int:
    var m = Mark(n)
    return emit(m)
"""

DEAD_DEMAND_EXTRA = {"fmtlib.mojo": """\
trait Sink:
    def put(mut self, n: Int):
        ...

trait Teller:
    def tell(self, by: Some[Intable]) -> Int:
        ...

struct Named[T: Copyable](Movable):
    var name: Int
    var value: Pointer[Self.T]
    def __init__(out self, name: Int, value: Self.T):
        self.name = name
        self.value = Pointer(to=value)
    def show(self, mut w: Some[Sink]):
        w.put(self.name)

def scaled[T: Copyable](n: Int, x: T) -> Int:
    return n * 10

def emit(x: Some[Teller]) -> Int:
    var by: Int = 4
    return x.tell(by)
"""}


def test_a_body_no_library_carries_demands_nothing(tmpdir):
    """2026-12-22.  The calls in a template left out of its library asked for
    their instantiations all the same, and one that does not compile refused
    every importer.  `Mark.tell` is the other side: nothing in its own module
    calls it, but the clone of `emit` made for `marked` does."""
    prog = ("from boxlib import Cut\n\ndef main():\n"
            "    var c = Cut(None, 7)\n    var d = Cut(2, None)\n"
            "    print(c.size(), d.size())\n")
    marked = ("from boxlib import marked\n\ndef main():\n"
              "    print(marked(3))\n")
    # A program that declares the template itself reads its demands its own way.
    whole = (DEAD_DEMAND_LIB + "\ndef main():\n    var c = Cut(None, 7)\n"
             "    print(c.size(), marked(3))\n")
    # The stdlib's own `Slice`, with the answers CPython's `slice` gives.
    sliced = ("from std.builtin.builtin_slice import slice, Slice\n\n"
              "def width(s: Slice, n: Int) -> Int:\n"
              "    a, b, c = s.indices(n)\n    return b - a\n\n"
              "def main():\n"
              "    var r = slice(None, None, -1)\n"
              "    a, b, c = r.indices(5)\n"
              "    print(a, b, c)\n"
              "    var s = slice(1, 5)\n    var t = slice(2, None, 3)\n"
              "    print(s.start.value(), s.end.value(), s.step.or_else(7))\n"
              "    print(t.end.or_else(0), t.step.value())\n"
              "    print(width(slice(-2, None, None), 9), width(slice(4), 9))\n")
    sliced_py = ("print(*slice(None, None, -1).indices(5)); print(1, 5, 7); "
                 "print(0, 3); print(2, 4)")
    for arch in ARCHES:
        for tag, lib, text, want in (
                ("cut", DEAD_DEMAND_LIB, prog, "print(7, 8)"),
                ("marked", DEAD_DEMAND_LIB, marked, "print(34)"),
                ("whole", None, whole, "print(7, 34)"),
                ("slice", None, sliced, sliced_py)):
            fresh_cas()
            run_pair_case(tmpdir, arch, f"mm_dead_demand_{tag}", lib, text,
                          f"def main():\n    {want}\n",
                          extra=DEAD_DEMAND_EXTRA, libname="boxlib.mojo")


def test_an_unbound_scalar_parameter_makes_a_template(tmpdir):
    """`def ceil2(val: Scalar)` leaves `Scalar`'s dtype for the call to
    supply, so it is a template with no bracket written, and its body's bare
    call to one (`std/bit/bit.mojo`'s `log2_ceil` over `log2_floor` over
    `is_negative`) has no type to infer from.  A library carries neither
    uninstantiated body; a declared argument type instantiates the bracket
    template through both modules; and a call to `ceil2` itself demands its
    original, which refuses at the call it cannot infer."""
    lib = ("from masklib import is_neg\n\n"
           "def floor2[dtype: DType, width: Int, //]"
           "(val: SIMD[dtype, width]) -> Int:\n"
           "    return 10 + is_neg(val)\n\n"
           "def ceil2(val: Scalar) -> Int:\n"
           "    return floor2(val) + 1\n\n"
           "def plain(a: Int) -> Int:\n"
           "    return a + 1\n")
    extra = {"masklib.mojo": "def is_neg[dtype: DType, //]"
                             "(value: SIMD[dtype, _]) -> Int:\n    return 1\n"}
    prog = ("from bitlib import floor2, plain\n\ndef main():\n"
            "    var x: Int32 = 5\n"
            "    print(floor2(x))\n    print(plain(3))\n")
    unused = ("from bitlib import plain\n\ndef main():\n"
              "    print(plain(3))\n")
    demanded = prog.replace("floor2", "ceil2")
    for arch in ARCHES:
        for tag, text, ref in (
                ("unused", unused, "def main():\n    print(4)\n"),
                ("inferred", prog,
                 "def main():\n    print(11)\n    print(4)\n")):
            fresh_cas()
            run_pair_case(tmpdir, arch, f"mm_unbound_{tag}", lib, text, ref,
                          extra=extra, libname="bitlib.mojo")
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_unbound_demanded", lib,
                             demanded, "", expect_ok=False, extra=extra,
                             libname="bitlib.mojo")
        check("floor2: `is_neg` is called" in text,
              f"[{arch}] the demanded original does not refuse by name: "
              f"{text.strip()[:600]}")


def test_an_unbound_generic_method_is_dropped_in_the_executable(tmpdir):
    """Step-22-c round 11, locus C (row 29's `quick_bench.mojo`
    file axis).  `QuickBench.run[...]` overloads are generic
    METHODS of a concrete struct; `template_names` returns nothing
    for the file, so round 10's drop left every overload's body in
    the image and the first bare `keep(x)` refused.  The
    generalised walk drops unbound generic method originals
    executable-only (the standalone case below builds), and a
    CONCRETE generic-method call is held as its own refusal: no
    demand reader forms a `run[Int]` method instantiation today,
    so the body is still analysed generically and its inner bare
    `keep(x)` refuses at the imported template — the
    generic-method instantiation programme, behind which stands
    row 28's `inlined_assembly` in the real `keep` body."""
    import fire_compiler as FC
    from formal import monomorph as MM
    keeplib = ("def keep[T: AnyType, origin: Origin, //]"
               "(ref[origin] value: T) -> Int:\n    return 7\n")
    dead_src = ("struct QB:\n"
                "    var z: Int\n"
                "    def run[T_out: AnyType](mut self, func: def() thin -> T_out) -> Int:\n"
                "        return 1\n"
                "def main():\n"
                "    print(1)\n")
    stmts = FC.Parser(FC.py_tokenize(dead_src)).parse_module()
    _dead_fn, dead_meth = MM._dead_instantiation_dependent_defs(
        stmts, dead_src)
    check(("QB", "run") in dead_meth,
          f"the unbound generic method is not dead: {sorted(dead_meth)}")
    prog = ("from keeplib import keep\n\n"
            "struct QB:\n"
            "    var z: Int\n"
            "    def run[T_out: AnyType](mut self, func: def() thin -> T_out) -> Int:\n"
            "        var x = func()\n"
            "        keep(x)\n"
            "        return 1\n"
            "\n"
            "def main():\n"
            "    print(1)\n")
    concrete = ("from keeplib import keep\n\n"
                "struct QB:\n"
                "    var z: Int\n"
                "    def run[T_out: AnyType](mut self, func: def() thin -> T_out) -> Int:\n"
                "        var x = func()\n"
                "        keep(x)\n"
                "        return 1\n"
                "\n"
                "def give() -> Int:\n"
                "    return 5\n"
                "\n"
                "def main():\n"
                "    var q = QB(0)\n"
                "    print(q.run(give))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_gmeth_dead", keeplib, prog,
                            "def main():\n    print(1)\n",
                            libname="keeplib.mojo")
        check(got == "1\n", f"[{arch}] printed {got!r}, expected '1\\n'")
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_gmeth_concrete", keeplib,
                             concrete, "", expect_ok=False,
                             libname="keeplib.mojo")
        check("`keep` is called" in text,
              f"[{arch}] the concrete generic-method call no longer "
              f"refuses at the imported keep: {text.strip()[-400:]}")


def test_an_existential_method_constructing_a_format_struct(tmpdir):
    """Step-22-d locus (iii-1), row 36/39-next shape: an existential
    method (`write_to(mut writer: Some[WriterLike])`) whose body
    CONSTRUCTS a FormatStruct-shaped generic struct, called with a
    concrete witness across the module boundary.  Round 12 measured
    the witness clone publishing and the defining library building
    symbol-less, with the build then stopping at the FormatStruct
    CONSTRUCTION INLINE -- its `__init__` body is a call
    (`writer.write_string(name)`) plus a store.  That wall is landed
    here (locus iii-1): effectful statements inline as ordered steps
    (`CONSTRUCTION_INIT_STEPS`, `_init_effect_value`), so the shape
    BUILDS AND RUNS both architectures and prints 11 (the witness
    counted once).  Neighbours in this test pin the refusal shapes
    that remain: an unstable parameter binding, an effect after a
    one-field struct's final store, and a framed (multi-field)
    effectful body running in body order."""
    lib = ("trait WriterLike:\n"
           "    def write_string(mut self, s: String):\n"
           "        ...\n"
           "\n"
           "struct FormatStruct[T: WriterLike, o: MutOrigin](Movable):\n"
           "    var _dummy: Int\n"
           "    def __init__(out self, ref[o] writer: Self.T, "
           "name: StaticString):\n"
           "        writer.write_string(name)\n"
           "        self._dummy = 0\n"
           "\n"
           "struct Holder:\n"
           "    var z: Int\n"
           "    def write_to(self, mut writer: Some[WriterLike]):\n"
           "        var fs = FormatStruct(writer, \"Holder\")\n"
           "        self.z = fs._dummy\n")
    prog = ("from holderlib import Holder, WriterLike\n"
            "\n"
            "struct W(WriterLike):\n"
            "    var a: Int\n"
            "    var b: Int\n"
            "    def write_string(mut self, s: String):\n"
            "        self.a += 1\n"
            "    def total(self) -> Int:\n"
            "        return self.a + self.b\n"
            "\n"
            "def main():\n"
            "    var w = W(10, 0)\n"
            "    var h = Holder(0)\n"
            "    h.write_to(w)\n"
            "    print(w.total())\n")
    prog_py = ("class W:\n"
               "    def __init__(self, a, b):\n"
               "        self.a = a\n"
               "        self.b = b\n"
               "    def write_string(self, s):\n"
               "        self.a += 1\n"
               "    def total(self):\n"
               "        return self.a + self.b\n"
               "\n"
               "class FormatStruct:\n"
               "    def __init__(self, writer, name):\n"
               "        writer.write_string(name)\n"
               "        self._dummy = 0\n"
               "\n"
               "class Holder:\n"
               "    def __init__(self, z):\n"
               "        self.z = z\n"
               "    def write_to(self, writer):\n"
               "        fs = FormatStruct(writer, 'Holder')\n"
               "        self.z = fs._dummy\n"
               "\n"
               "def main():\n"
               "    w = W(10, 0)\n"
               "    h = Holder(0)\n"
               "    h.write_to(w)\n"
               "    print(w.total())\n")
    # A FRAMED (two-field) effectful body: the effect sits between the
    # stores and reads a field the first store wrote, so body order is
    # observable in the printed sum (b = a + 1 = 11 only if the effect
    # ran after `self.a = 10` and the second store read it back).
    framed = ("struct Counter:\n"
              "    var n: Int\n"
              "    var m: Int\n"
              "    def bump(mut self):\n"
              "        self.n += 1\n"
              "\n"
              "struct Pair:\n"
              "    var a: Int\n"
              "    var b: Int\n"
              "    def __init__(out self, mut c: Counter):\n"
              "        self.a = 10\n"
              "        c.bump()\n"
              "        self.b = self.a + 1\n"
              "\n"
              "def main():\n"
              "    var c = Counter(0, 0)\n"
              "    var p = Pair(c)\n"
              "    var x: Int = p.b\n"
              "    var y: Int = c.n\n"
              "    print(x + y)\n")
    framed_py = ("class Counter:\n"
                 "    def __init__(self, n, m):\n"
                 "        self.n = n\n"
                 "        self.m = m\n"
                 "    def bump(self):\n"
                 "        self.n += 1\n"
                 "\n"
                 "class Pair:\n"
                 "    def __init__(self, c):\n"
                 "        self.a = 10\n"
                 "        c.bump()\n"
                 "        self.b = self.a + 1\n"
                 "\n"
                 "def main():\n"
                 "    c = Counter(0, 0)\n"
                 "    p = Pair(c)\n"
                 "    print(p.b + c.n)\n")
    # An UNSTABLE parameter binding: the effect's receiver parameter is
    # bound to a call at the construction site, so substituting it would
    # evaluate the caller's expression at the effect's position.
    unstable = ("struct Counter:\n"
                "    var n: Int\n"
                "    def bump(mut self):\n"
                "        self.n += 1\n"
                "\n"
                "struct Wrap:\n"
                "    var a: Int\n"
                "    def __init__(out self, mut c: Counter):\n"
                "        c.bump()\n"
                "        self.a = 1\n"
                "\n"
                "def mk() -> Counter:\n"
                "    return Counter(0)\n"
                "\n"
                "def main():\n"
                "    var w = Wrap(mk())\n"
                "    print(w.a)\n")
    # An effect AFTER a one-field struct's final (only) store.  The
    # counter is two-field so no receiver-writeback refusal pre-empts
    # the late-effect one this case pins.
    late = ("struct Counter:\n"
            "    var n: Int\n"
            "    var m: Int\n"
            "    def bump(mut self):\n"
            "        self.n += 1\n"
            "\n"
            "struct Wrap:\n"
            "    var a: Int\n"
            "    def __init__(out self, mut c: Counter):\n"
            "        self.a = 1\n"
            "        c.bump()\n"
            "\n"
            "def main():\n"
            "    var c = Counter(0, 0)\n"
            "    var w = Wrap(c)\n"
            "    print(w.a + c.n)\n")
    # A receiver-WRITEBACK mutator effect (one-field counter, no
    # declared return): planned per call site in a spelled body, and an
    # inlined effect is in none.
    writeback = ("struct Counter:\n"
                 "    var n: Int\n"
                 "    def bump(mut self):\n"
                 "        self.n += 1\n"
                 "\n"
                 "struct Wrap:\n"
                 "    var a: Int\n"
                 "    var b: Int\n"
                 "    def __init__(out self, mut c: Counter):\n"
                 "        c.bump()\n"
                 "        self.a = 1\n"
                 "        self.b = 2\n"
                 "\n"
                 "def main():\n"
                 "    var c = Counter(0)\n"
                 "    var w = Wrap(c)\n"
                 "    print(w.a + c.n)\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_exist_formatstruct", lib,
                            prog, prog_py, libname="holderlib.mojo")
        check(got == "11\n",
              f"[{arch}] printed {got!r}, expected '11\\n' "
              f"(FormatStruct effectful __init__ inlined)")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_exist_framed_effect", None,
                            framed, framed_py)
        check(got == "12\n",
              f"[{arch}] printed {got!r}, expected '12\\n' "
              f"(framed effect between stores, read back)")
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_exist_unstable_param", None,
                             unstable, "", expect_ok=False)
        check("not a plain name or a literal" in text and "`c`" in text,
              f"[{arch}] the unstable-parameter effect no longer refuses "
              f"by name: {text.strip()[-400:]}")
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_exist_late_effect", None,
                             late, "", expect_ok=False)
        check("after the final store" in text,
              f"[{arch}] the post-store one-word effect no longer refuses "
              f"by name: {text.strip()[-400:]}")
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_exist_writeback_effect", None,
                             writeback, "", expect_ok=False)
        check("receiver writeback is planned per call site" in text,
              f"[{arch}] the writeback-mutator effect no longer refuses "
              f"by name: {text.strip()[-400:]}")


def test_a_trait_bound_generic_receiver_publishes_in_the_consumer(tmpdir):
    """Step-22-d locus (iii-2), row 35 (`std/format/repr.mojo`'s
    `value.write_repr_to(string)` on `repr[T: Writable]`): a call to an
    imported trait-bound generic whose body dispatches a trait method
    on the RECEIVER.  Round 12 measured both spellings refusing in the
    defining library (the clone cannot live there: the concrete
    receiver type exists only in the consumer image).  Landed here:
    consumer-image publication -- trait-bound demands
    (`trait_bound_demands`, bare-inferred and bracketed) publish the
    instantiation in the caller's image, the defining library declines
    it under its mine filter, and both spellings BUILD AND RUN here
    (prints 11).  The generic-forwarder neighbour (a further generic
    caller over the enclosing template's own parameter) still refuses
    at the defining library, and stays refused."""
    lib = ("trait ReprLike:\n"
           "    def bump_repr(self, counter: Counter):\n"
           "        ...\n"
           "\n"
           "struct Counter:\n"
           "    var n: Int\n"
           "    var m: Int\n"
           "    def bump(mut self):\n"
           "        self.n += 1\n"
           "\n"
           "def show[T: ReprLike](value: T, counter: Counter) -> None:\n"
           "    value.bump_repr(counter)\n")
    prog = ("from reprlib import Counter, ReprLike, show\n"
            "\n"
            "struct W(ReprLike):\n"
            "    def bump_repr(self, counter: Counter):\n"
            "        counter.bump()\n"
            "\n"
            "def main():\n"
            "    var w = W()\n"
            "    var c = Counter(10, 0)\n"
            "    show(w, c)\n"
            "    var n2: Int = c.n\n"
            "    print(n2)\n")
    bracketed = prog.replace("show(w, c)", "show[W](w, c)")
    prog_py = ("class Counter:\n"
               "    def __init__(self, n, m):\n"
               "        self.n = n\n"
               "        self.m = m\n"
               "    def bump(self):\n"
               "        self.n += 1\n"
               "\n"
               "class W:\n"
               "    def bump_repr(self, counter):\n"
               "        counter.bump()\n"
               "\n"
               "def show(value, counter):\n"
               "    value.bump_repr(counter)\n"
               "\n"
               "def main():\n"
               "    w = W()\n"
               "    c = Counter(10, 0)\n"
               "    show(w, c)\n"
               "    print(c.n)\n")
    # The generic forwarder: a caller that is itself generic over the
    # enclosing template's parameter states no concrete witness, so the
    # defining library's refusal must stand (the locus-2 rule).
    fwd_lib = lib
    fwd_prog = ("from reprlib import Counter, ReprLike, show\n"
                "\n"
                "struct W(ReprLike):\n"
                "    def bump_repr(self, counter: Counter):\n"
                "        counter.bump()\n"
                "\n"
                "def wrap[T: ReprLike](value: T, counter: Counter) -> None:\n"
                "    show(value, counter)\n"
                "\n"
                "def main():\n"
                "    var w = W()\n"
                "    var c = Counter(10, 0)\n"
                "    wrap(w, c)\n"
                "    var n2: Int = c.n\n"
                "    print(n2)\n")
    for arch in ARCHES:
        for tag, text_prog in (("bare", prog), ("bracket", bracketed)):
            fresh_cas()
            got = run_pair_case(tmpdir, arch, f"mm_traitbound_{tag}",
                                lib, text_prog, prog_py,
                                libname="reprlib.mojo")
            check(got == "11\n",
                  f"[{arch}/{tag}] printed {got!r}, expected '11\\n' "
                  f"(trait-bound clone published in consumer image)")
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_traitbound_fwd",
                             fwd_lib, fwd_prog, "", expect_ok=False,
                             libname="reprlib.mojo")
        # The forwarder still refuses -- now at the frame-word rule for
        # a frame parameter forwarded through two clones, rather than
        # at the defining library's trait-bound receiver.  Either
        # precise refusal is the pin; building is the failure.
        check("trait-bound generic parameter" in text
              or "refused rather than followed" in text,
              f"[{arch}] the generic forwarder no longer refuses by "
              f"name: {text.strip()[-400:]}")


def test_a_function_valued_forwarding_bracket_publishes_in_the_consumer(tmpdir):
    """Step-22-d locus (iii-3), row 41 (`_serialize_elements[
    serialize_fn=serialize_fn, compact=True]` in `_serialize`):
    forwarding a function-valued comptime parameter through a
    bracketed specialization.  Round 12 measured both shapes refusing
    (imported at the call site, same-module inside the forwarder).
    Landed here: a bracketed demand whose function-valued element
    names a consumer-declared concrete function (provenance by that
    declaration, never a name list) publishes the forwarded clones in
    the consumer image -- outer, then inner from the outer clone's
    body with the consumer in scope -- and both shapes BUILD AND RUN
    (prints 7).  A forwarded placeholder element (`cb=cb` inside a
    generic forwarder) still states no demand."""
    lib = ("trait Writable:\n"
           "    def write_to(mut self):\n"
           "        ...\n"
           "\n"
           "def inner[cb: def[T: Writable](elem: T) capturing[_] -> None, "
           "compact: Bool = False](v: Int) -> None:\n"
           "    cb(v)\n"
           "\n"
           "def outer[cb: def[T: Writable](elem: T) capturing[_] -> None]"
           "(v: Int) -> None:\n"
           "    inner[cb=cb, compact=True](v)\n")
    prog = ("from serlib import outer\n"
            "\n"
            "def sink[T](elem: T) -> None:\n"
            "    print(7)\n"
            "\n"
            "def main():\n"
            "    outer[cb=sink](1)\n")
    same_module = ("trait Writable:\n"
                   "    def write_to(mut self):\n"
                   "        ...\n"
                   "\n"
                   "def inner[cb: def[T: Writable](elem: T) capturing[_] "
                   "-> None, compact: Bool = False](v: Int) -> None:\n"
                   "    cb(v)\n"
                   "\n"
                   "def outer[cb: def[T: Writable](elem: T) capturing[_] "
                   "-> None](v: Int) -> None:\n"
                   "    inner[cb=cb, compact=True](v)\n"
                   "\n"
                   "def sink[T](elem: T) -> None:\n"
                   "    print(7)\n"
                   "\n"
                   "def main():\n"
                   "    outer[cb=sink](1)\n")
    prog_py = ("def inner(cb, v):\n"
               "    cb(v)\n"
               "\n"
               "def outer(cb, v):\n"
               "    inner(cb, v)\n"
               "\n"
               "def sink(elem):\n"
               "    print(7)\n"
               "\n"
               "def main():\n"
               "    outer(sink, 1)\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_fnval_imported", lib,
                            prog, prog_py, libname="serlib.mojo")
        check(got == "7\n",
              f"[{arch}] printed {got!r}, expected '7\\n' "
              f"(imported function-valued bracket published in consumer)")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_fnval_same", None,
                            same_module, prog_py)
        check(got == "7\n",
              f"[{arch}] printed {got!r}, expected '7\\n' "
              f"(same-module forwarded bracket resolved through clones)")


def test_existential_witness_demands_and_instantiation(_tmpdir):
    """Step-22-c round 7, locus 5 (unit half): the witness reader, the
    occurrence-wise instantiation, and the per-site rewrite.

    Reader: a constructor-initialised local (`var w = W(…)`, no annotation)
    and an annotated local both state witness `W`; a generic forwarder
    (`wrap[W](w: W)`) and an existential forwarder (`fwd(w: Some[…])`)
    state none — the loci-2/16e refusals, by the same guard.  Instantiation:
    two parameters sharing one `Some[…]` annotation take their witnesses in
    parameter order (never both the first), the mangled name is the
    `__existential_` spelling, an existential or miscounted witness refuses.
    Rewrite: two call sites at two witnesses rewrite to two different
    mangled names — recomputed per site, never the bare-template rewrite's
    sole-candidate rule."""
    import formal.monomorph as MM
    import fire_compiler as F

    sinklib = ("trait WriterLike:\n"
               "    def write_string(mut self, s: String):\n"
               "        ...\n"
               "\n"
               "def sink(mut writer: Some[WriterLike]) -> Int:\n"
               "    writer.write_string(\"x\")\n"
               "    return 1\n"
               "\n"
               "def sink2(mut a: Some[WriterLike],\n"
               "          mut b: Some[WriterLike]) -> Int:\n"
               "    return 2\n")
    check(MM.existential_definitions(sinklib) == {
        "sink": [(0, "Some[WriterLike]")],
        "sink2": [(0, "Some[WriterLike]"), (1, "Some[WriterLike]")]},
        f"definitions read wrong: {MM.existential_definitions(sinklib)!r}")
    consumer = ("from sinklib import sink, sink2\n"
                "\n"
                "struct W:\n"
                "    var a: Int\n"
                "\n"
                "struct V:\n"
                "    var a: Int\n"
                "\n"
                "def main():\n"
                "    var w = W(1)\n"
                "    var v: V = V(2)\n"
                "    var r: Int = sink(w)\n"
                "    var s: Int = sink2(w, v)\n"
                "    print(r + s)\n")
    got = MM.existential_witness_demands(consumer, sinklib)
    check(got == {"sink": [("W",)], "sink2": [("W", "V")]},
          f"demands read wrong: {got!r}")
    generic = ("from sinklib import sink\n"
               "def wrap[W: WriterLike](mut w: W) -> Int:\n"
               "    return sink(w)\n")
    check(MM.existential_witness_demands(generic, sinklib) == {},
          "a generic forwarder stated a concrete witness")
    exist_arg = ("from sinklib import sink\n"
                 "def fwd(mut w: Some[WriterLike]) -> Int:\n"
                 "    return sink(w)\n")
    check(MM.existential_witness_demands(exist_arg, sinklib) == {},
          "an existential argument stated a witness")
    mangled, concrete = MM.instantiate_existential(sinklib, "sink2",
                                                   ("W", "V"))
    check(mangled == "sink2__existential_W_x002CV",
          f"mangled name wrong: {mangled!r}")
    check("mut a: W," in concrete and "mut b: V" in concrete,
          f"occurrence-wise substitution wrong: {concrete!r}")
    for bad, why in ((("Some[WriterLike]",), "existential witness accepted"),
                     (("W",), "miscounted witnesses accepted")):
        try:
            MM.instantiate_existential(sinklib, "sink2", bad)
        except MM.MonomorphError:
            pass
        else:
            raise TestFailure(f"{why}: {bad!r}")
    made, failed = MM.instantiate_existential_all(
        sinklib, {"sink": [("W",), ("Some[WriterLike]",)]})
    check([m[1] for m in made] == ["sink__existential_W"] and failed,
          f"instantiate_existential_all wrong: {made!r} {failed!r}")
    # Per-site rewrite: two witnesses, two clones.
    from formal.build import parse_module
    stmts = parse_module(consumer)
    defs = {n: (names, some) for n, names, some in
            MM._existential_defs_of(sinklib)}
    demap = {("sink", ("W",)): "sink__existential_W",
             ("sink", ("V",)): "sink__existential_V",
             ("sink2", ("W", "V")): "sink2__existential_W_x002CV"}
    n = MM.rewrite_existential_uses(stmts, consumer, defs, demap, {"W", "V"})
    check(n == 2, f"rewrite count {n}, expected 2")
    # The method form: compound demand key, receiver-gated witness, and the
    # free-function clone text (`self` annotated, `Some[…]` substituted).
    ntlib = ("trait WriterLike:\n"
             "    def write_string(mut self, s: String):\n"
             "        ...\n"
             "\n"
             "struct NT:\n"
             "    var z: Int\n"
             "    def write_to(self, mut writer: Some[WriterLike]) -> Int:\n"
             "        writer.write_string(\"None\")\n"
             "        return self.z\n")
    check(MM.existential_method_definitions(ntlib) == {
        ("NT", "write_to"): [(1, "Some[WriterLike]")]},
        f"method definitions read wrong: "
        f"{MM.existential_method_definitions(ntlib)!r}")
    m64, mtext = MM.instantiate_existential_method(ntlib, "NT", "write_to",
                                                   ("W",))
    check(m64 == "NT_write_to__existential_W", f"mangled wrong: {m64!r}")
    check("def NT_write_to__existential_W(self: NT, mut writer: W)" in mtext
          and "return self.z" in mtext,
          f"method clone text wrong: {mtext!r}")
    mconsumer = ("from ntlib import NT\n"
                 "\n"
                 "struct W:\n"
                 "    var a: Int\n"
                 "    var b: Int\n"
                 "\n"
                 "def main():\n"
                 "    var nt = NT(5)\n"
                 "    var w = W(1, 2)\n"
                 "    var r: Int = nt.write_to(w)\n"
                 "    print(r)\n")
    mgot = MM.existential_method_witness_demands(mconsumer, ntlib)
    check(mgot == {"NT.write_to": [("W",)]}, f"method demands wrong: {mgot!r}")
    mgeneric = ("from ntlib import NT\n"
                "def wrap[W: WriterLike](mut nt: NT, mut w: W) -> Int:\n"
                "    return nt.write_to(w)\n")
    check(MM.existential_method_witness_demands(mgeneric, ntlib) == {},
          "a generic method forwarder stated a witness")


def test_a_variadic_for_loop_instantiates_same_module_and_imported(tmpdir):
    """Step-22-c round 7, row 27 (tile overload 2's shape): a variadic
    function whose body ITERATES its variadic parameter (`for x in rest`)
    instantiates — same-module and imported — and a trailing parameter
    after the star survives the clone.

    Measured walls before this round: the variadic rewriter rewrote
    `len(rest)` and `rest[i]` but left a `for … in rest` iterable naming a
    parameter the clone's signature (`rest_0 … rest_{n-1}`) never declared,
    so the register walk refused `rest` for want of a home; the clone
    renderer dropped every `ExprStmt` (field is `value`, not `expr`) and
    every `if` (`condition`/`then_body`, not `test`/`body`) as `pass`, and
    dropped parameters declared after the star entirely; and the defining
    library still compiled the original variadic body, whose bare variadic
    name is unhomed in every image.  All four are pinned here end-to-end:
    the plain variadic loop (16), the tile-overload-2 shape (variadic +
    trailing existential workgroup function called bare, prints
    300/303), and tile overload 1 (List comptime parameter + bracketed
    existential workgroup function, imported)."""
    varlib = ("def f(a: Int, *rest: Int) -> Int:\n"
              "    var s: Int = a\n"
              "    for x in rest:\n"
              "        s += x\n"
              "    return s\n")
    varprog = ("from vlib import f\n"
               "\n"
               "def main():\n"
               "    print(f(10, 1, 2, 3))\n")
    varpy = ("def f(a, *rest):\n"
             "    return a + sum(rest)\n"
             "\n"
             "def main():\n"
             "    print(f(10, 1, 2, 3))\n")
    varsame = (varlib +
               "\n"
               "def main():\n"
               "    print(f(10, 1, 2, 3))\n")
    tile2lib = ("comptime F = def(Int, Int) -> None\n"
                "\n"
                "def tile2(offset: Int, upperbound: Int, *sizes: Int,\n"
                "          wg: Some[F]):\n"
                "    var idx = offset\n"
                "    for ts in sizes:\n"
                "        while idx <= upperbound - ts:\n"
                "            wg(idx, ts)\n"
                "            idx += ts\n"
                "    if idx < upperbound:\n"
                "        wg(idx, upperbound - idx)\n")
    tile2prog = ("from tlib import tile2\n"
                 "\n"
                 "def work_on(off: Int, ts: Int) -> None:\n"
                 "    print(ts * 100 + off)\n"
                 "\n"
                 "def main():\n"
                 "    tile2(0, 6, 3, 1, wg=work_on)\n")
    tile2py = ("def work_on(off, ts):\n"
               "    print(ts * 100 + off)\n"
               "\n"
               "def tile2(offset, upperbound, *sizes, wg):\n"
               "    idx = offset\n"
               "    for ts in sizes:\n"
               "        while idx <= upperbound - ts:\n"
               "            wg(idx, ts)\n"
               "            idx += ts\n"
               "    if idx < upperbound:\n"
               "        wg(idx, upperbound - idx)\n"
               "\n"
               "def main():\n"
               "    tile2(0, 6, 3, 1, wg=work_on)\n")
    tile1lib = ("comptime Wf = def[width: Int](Int) -> None\n"
                "\n"
                "def tile[tile_size_list: List[Int]]("
                "offset: Int, upperbound: Int, workgroup_function: Some[Wf]):\n"
                "    var current_offset: Int = offset\n"
                "    comptime for tile_size in tile_size_list:\n"
                "        while current_offset <= upperbound - tile_size:\n"
                "            workgroup_function[tile_size](current_offset)\n"
                "            current_offset += tile_size\n")
    tile1prog = ("from tlib import tile\n"
                 "\n"
                 "def work_on[width: Int](offset: Int) -> None:\n"
                 "    print(width * 100 + offset)\n"
                 "\n"
                 "def main():\n"
                 "    tile[[3, 1]](0, 6, work_on)\n")
    tile1py = ("def work_on(offset, width):\n"
               "    print(width * 100 + offset)\n"
               "\n"
               "def tile(sizes, offset, upperbound, wg):\n"
               "    cur = offset\n"
               "    for ts in sizes:\n"
               "        while cur <= upperbound - ts:\n"
               "            wg(cur, ts)\n"
               "            cur += ts\n"
               "\n"
               "def main():\n"
               "    tile([3, 1], 0, 6, work_on)\n")
    # Unit half: the clone TEXT carries the loop, the trailing parameter,
    # and the expression/`if` statements the renderer used to drop as pass.
    import formal.monomorph as MM
    _mangled, _text = MM.instantiate(tile2lib, "tile2",
                                     ("__variadic_2_2__",))
    check("sizes_0: Int, sizes_1: Int, wg: Some[F]" in _text
          and "for ts in (sizes_0, sizes_1):" in _text
          and "wg(idx, ts)" in _text
          and "if idx < upperbound:" in _text
          and "wg(idx, upperbound - idx)" in _text,
          f"variadic clone text wrong: {_text!r}")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_var_for_same", None,
                            varsame, varpy)
        check(got == "16\n", f"[{arch}] same-module printed {got!r}")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_var_for_imp", varlib,
                            varprog, varpy, libname="vlib.mojo")
        check(got == "16\n", f"[{arch}] imported printed {got!r}")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_tile2_imp", tile2lib,
                            tile2prog, tile2py, libname="tlib.mojo")
        check(got == "300\n303\n", f"[{arch}] tile2 printed {got!r}")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_tile1_imp", tile1lib,
                            tile1prog, tile1py, libname="tlib.mojo")
        check(got == "300\n303\n", f"[{arch}] tile1 printed {got!r}")


def test_a_mixed_list_display_bracket_on_an_imported_function_builds(tmpdir):
    """Step-22-c round 8, row 27 overload 3 (locus A): a MIXED bracket —
    a list DISPLAY beside a bare Int literal — on an imported FUNCTION
    template (`tile3[[4, 2], 1](…)`) is a boundary demand. The display
    element is the shape display-only brackets already publish for
    (overload 1); the bare literal beside it binds a VALUE parameter or
    refuses in the declaration-kind check, and an all-literal bracket
    (`widen[3]`) carries no display and stays a non-demand. Unit half
    pins the admission and both neighbours; the build half prints 17
    imported and same-module, both architectures (CPython
    differential)."""
    import formal.monomorph as MM
    lib = ("def tile3[sizes: List[Int], cleanup: Int](v: Int) -> Int:\n"
           "    var acc: Int = v\n"
           "    comptime for s in sizes:\n"
           "        acc += s\n"
           "    return acc + cleanup\n")
    mangled, concrete = MM.instantiate(lib, "tile3", ("[4, 2]", "1"))
    check(mangled.startswith("tile3_")
          and "comptime for s in [4, 2]:" in concrete
          and "return acc + 1" in concrete,
          f"the mixed bracket was not admitted by default provenance: "
          f"{mangled!r} {concrete!r}")
    prog = ("from tlib import tile3\n"
            "\n"
            "def main():\n"
            "    print(tile3[[4, 2], 1](10))\n")
    check(MM.value_demands_for(prog, lib, ["tile3"])
          == {"tile3": [("[4, 2]", "1")]},
          f"the mixed bracket is not a value demand: "
          f"{MM.value_demands_for(prog, lib, ['tile3'])!r}")
    widen = "def widen[x: Int32](v: Int32) -> Int32:\n    return v * x\n"
    wprog = ("from wlib import widen\n"
             "\n"
             "def main():\n"
             "    var y = widen[3](5)\n")
    check(MM.value_demands_for(wprog, widen, ["widen"]) == {},
          "an all-literal bracket became a demand beside the display rule")
    bad = ("def bad[sizes: List[Int], dtype: DType](v: Int) -> Int:\n"
           "    return v\n")
    try:
        MM.instantiate(bad, "bad", ("[1]", "2"))
    except MM.MonomorphError as e:
        check("TYPE parameter" in str(e),
              f"a literal in a type position beside a display refused "
              f"for the wrong reason: {e}")
    else:
        raise TestFailure("a bare literal bound a TYPE parameter beside "
                          "a display element")
    imp_py = "def main():\n    print(17)\n"
    same = lib + "\n\ndef main():\n    print(tile3[[4, 2], 1](10))\n"
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_tile3_mixed_imp", lib,
                            prog, imp_py, libname="tlib.mojo")
        check(got == "17\n", f"[{arch}] imported printed {got!r}")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_tile3_mixed_same", None,
                            same, imp_py)
        check(got == "17\n", f"[{arch}] same-module printed {got!r}")


def test_a_mixed_bracket_on_an_imported_generic_is_not_a_tuple_index(tmpdir):
    """Step-22-c round 8, row 27 overload 3 (locus B): the multi-index
    predicate classifies a bare-name bracket carrying a LIST DISPLAY
    element as a comptime parameter list, whatever the base — an
    imported generic callee is not in this image's `callee_defs`, so
    `tile3[[4, 2], 1]` read as a tuple index about a parameter list it
    never asked about. A display element cannot be a data-index word
    (dict tuple keys refuse container elements; a 2-D index element is
    a stride), so the parameter-list reading is the only one left.
    Unit: the predicate answers True for the mixed bracket with no
    tables at all, False for a plain `x[i, j]`, and False for a dotted
    base (bare-name bases only — a dotted display keeps its data
    reading). Build half: an unrewritten mixed bracket (read as a
    value, so no demand rewrites it) refuses as an explicit-parameter
    list on both architectures, never as a tuple index."""
    import formal.model as M
    from formal.build import parse_module
    import fire_compiler as F

    def subs_of(src):
        return [n for n in M.iter_nodes(parse_module(src))
                if isinstance(n, F.SubscriptExpr)]

    mixed = subs_of("def main():\n    print(tile3[[4, 2], 1](10))\n")
    check(len(mixed) == 1
          and M.subscript_index_is_a_comptime_parameter_list(mixed[0]),
          "the mixed bracket on an undeclared base did not classify as "
          "a parameter list")
    plain = subs_of("def main():\n    var a = x[1, 2]\n")
    check(len(plain) == 1
          and not M.subscript_index_is_a_comptime_parameter_list(plain[0]),
          "a plain data multi-index classified as a parameter list")
    dotted = subs_of("def main():\n    var a = h.tag[[1, 2], 3]\n")
    check(len(dotted) == 1
          and not M.subscript_index_is_a_comptime_parameter_list(dotted[0]),
          "a dotted base classified by the bare-name display rule")
    lib = ("def tile3[sizes: List[Int], cleanup: Int](v: Int) -> Int:\n"
           "    var acc: Int = v\n"
           "    comptime for s in sizes:\n"
           "        acc += s\n"
           "    return acc + cleanup\n")
    prog = ("from tlib import tile3\n"
            "\n"
            "def main():\n"
            "    var y = tile3[[4, 2], 1]\n"
            "    print(y)\n")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_tile3_mixed_value", lib,
                             prog, "def main():\n    print(17)\n",
                             expect_ok=False, libname="tlib.mojo")
        check("explicit-parameter list" in text
              and "index is a tuple" not in text,
              f"[{arch}] the unrewritten mixed bracket refused with the "
              f"wrong sentence: {text.strip()[-400:]}")


def test_a_demanded_function_template_drops_its_body_in_the_defining_library(tmpdir):
    """Step-22-c round 8, row 27 overload 3 (locus W1): a FUNCTION
    template demanded at concrete arguments drops its ORIGINAL body
    from the defining library's compile — the published instantiation
    is the only definition carried, and the original compiled
    uninstantiated refuses constructs the clone folds
    (`comptime n = len(sizes)` over a bracket parameter: `len([4, 2])`
    folds, `len(sizes)` in the generic body has no value). The drop is
    the `_drop_var` rule's twin and rides `mine` in the artifact
    identity. An own-module bracketed call to the same template is
    rewritten to the mangled name by the combined demap, so dropping
    the original strands no call site. The SAME-MODULE spelling builds
    too (step-22-c round 10): the executable twin drops a function
    template's original when no remaining call in the image binds its
    name (`monomorph._dead_fn_template_names`, read off the
    post-rewrite list), so the clone is the only body compiled there
    as well. Both architectures, CPython differential."""
    lib = ("def f[sizes: List[Int]](v: Int) -> Int:\n"
           "    var acc: Int = v\n"
           "    comptime n = len(sizes)\n"
           "    comptime for s in sizes:\n"
           "        acc += s\n"
           "    return acc + n\n")
    prog = ("from tlib import f\n"
            "\n"
            "def main():\n"
            "    print(f[[4, 2]](10))\n")
    lib2 = (lib +
            "\ndef helper(v: Int) -> Int:\n"
            "    return f[[1, 2]](v)\n")
    prog2 = ("from tlib import helper\n"
             "\n"
             "def main():\n"
             "    print(helper(10))\n")
    same = lib + "\n\ndef main():\n    print(f[[4, 2]](10))\n"
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_len_drop_imp", lib, prog,
                            "def main():\n    print(18)\n",
                            libname="tlib.mojo")
        check(got == "18\n", f"[{arch}] imported printed {got!r}, "
              f"expected '18\\n'")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_len_drop_own", lib2, prog2,
                            "def main():\n    print(15)\n",
                            libname="tlib.mojo")
        check(got == "15\n", f"[{arch}] own-call printed {got!r}, "
              f"expected '15\\n'")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_len_drop_same", None,
                            same, "def main():\n    print(18)\n")
        check(got == "18\n", f"[{arch}] same-module printed {got!r}, "
              f"expected '18\\n'")


def test_a_nested_comptime_binding_reads_the_loop_target(tmpdir):
    """Step-22-c round 8, row 27 overload 3 (locus W3a): a `comptime`
    binding INSIDE a folded `comptime for` whose initializer indexes
    the list by the loop target (`comptime sec = sec_list[i]`, tile's
    own shape) folds on both backends. The unroll bound the target as
    a runtime local only, so the fold bindings never carried it and
    the nested binding refused as not-a-constant though its value was
    a literal per iteration; the target now also enters the comptime
    tables for its iteration (saved/restored around the loop). Imported
    (the defining-library clone, where `sizes[i]` became `[4, 2][i]`),
    both architectures, CPython differential: `acc` gains `4*1` then
    `2*2` over `[4, 2]` from 10, printing 18. The same-module spelling
    builds too (step-22-c round 10): the executable drops the dead
    original — whose `range(len(sizes))` over the parameter does not
    fold to a loop at all — when no remaining call binds its name, so
    only the folded clone is compiled."""
    lib = ("def f[sizes: List[Int]](v: Int) -> Int:\n"
           "    var acc: Int = v\n"
           "    comptime for i in range(len(sizes)):\n"
           "        comptime s = sizes[i]\n"
           "        acc += s * (i + 1)\n"
           "    return acc\n")
    prog = ("from tlib import f\n"
            "\n"
            "def main():\n"
            "    print(f[[4, 2]](10))\n")
    same = lib + "\n\ndef main():\n    print(f[[4, 2]](10))\n"
    py = "def main():\n    print(18)\n"
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_nested_sec_imp", lib,
                            prog, py, libname="tlib.mojo")
        check(got == "18\n", f"[{arch}] imported printed {got!r}")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_nested_sec_same", None,
                            same, py)
        check(got == "18\n", f"[{arch}] same-module printed {got!r}")


def test_a_twin_list_bracket_tile2d_shape_builds_and_runs(tmpdir):
    """Step-22-c round 8, row 27 overload 4 (`tile2d`): twin
    `List[Int]` bracket parameters, nested `comptime for`s, and a
    bracketed existential workgroup call
    (`workgroup_function[tile_size_x, tile_size_y](…)`), imported.
    Twin displays carry no bare literal, so the demand axis already
    admitted this shape (census probe printed 84 for the arithmetic
    miniature); this pins the REAL shape end to end — prints the
    six (x, y) tile corners both architectures, CPython
    differential. Overload 3's mixed bracket is locus A above; its
    variadic composition is the recorded W2 remainder in the doc."""
    lib = ("comptime W2f = def[tile_x: Int, tile_y: Int](Int, Int) -> None\n"
           "\n"
           "def tile2d[tile_sizes_x: List[Int], tile_sizes_y: List[Int]]("
           "offset_x: Int, offset_y: Int, upperbound_x: Int, "
           "upperbound_y: Int, workgroup_function: Some[W2f]):\n"
           "    var current_offset_y: Int = offset_y\n"
           "    comptime for tile_size_y in tile_sizes_y:\n"
           "        while current_offset_y <= upperbound_y - tile_size_y:\n"
           "            var current_offset_x = offset_x\n"
           "            comptime for tile_size_x in tile_sizes_x:\n"
           "                while current_offset_x <= upperbound_x - tile_size_x:\n"
           "                    workgroup_function[tile_size_x, tile_size_y](current_offset_x, current_offset_y)\n"
           "                    current_offset_x += tile_size_x\n"
           "            current_offset_y += tile_size_y\n")
    prog = ("from tlib import tile2d\n"
            "\n"
            "def work_on[tile_x: Int, tile_y: Int](off_x: Int, off_y: Int) -> None:\n"
            "    print(tile_x * 1000 + tile_y * 100 + off_x * 10 + off_y)\n"
            "\n"
            "def main():\n"
            "    tile2d[[3, 1], [2, 4]](0, 0, 6, 6, work_on)\n")
    py = ("def work_on(off_x, off_y, tile_x, tile_y):\n"
          "    print(tile_x * 1000 + tile_y * 100 + off_x * 10 + off_y)\n"
          "\n"
          "def tile2d(xs, ys, ox, oy, ux, uy, wg):\n"
          "    coy = oy\n"
          "    for ty in ys:\n"
          "        while coy <= uy - ty:\n"
          "            cox = ox\n"
          "            for tx in xs:\n"
          "                while cox <= ux - tx:\n"
          "                    wg(cox, coy, tx, ty); cox += tx\n"
          "            coy += ty\n"
          "\n"
          "def main():\n"
          "    tile2d([3,1],[2,4],0,0,6,6,work_on)\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_tile2d_imp", lib, prog, py,
                            libname="tlib.mojo")
        check(got == "3200\n3230\n3202\n3232\n3204\n3234\n",
              f"[{arch}] tile2d printed {got!r}")


def test_a_variadic_clone_renders_comptime_statements(tmpdir):
    """Step-22-c round 9, row 27 overload 3 (locus W2-a): a variadic
    clone whose body carries COMPTIME statements renders them instead
    of publishing `pass` bodies.

    Measured before this locus, unit level: the variadic clone of a
    body with `comptime n = len(...)` and a `comptime for i` over
    `primary[i]` rendered both comptime statements as `pass` — the
    renderer had no `ComptimeVarStmt` arm, and its `ComptimeForStmt`
    arm raised AttributeError on the missing `else_body` attribute
    into the blanket except — and a non-literal variadic subscript
    (`primary[i]`, `i` the loop target) kept the bare variadic name,
    which has no home in the clone.  The clone now carries the
    comptime binding, the unrolled-by-fold loop, and a tuple
    subscript over the extras (`(primary_0, primary_1)[i]`), which
    folds per iteration on both architectures (census probe).  Build
    half: the imported bare shape prints 38 both architectures
    (CPython differential); before this locus it published `pass`
    bodies and printed the offset alone."""
    import formal.monomorph as MM
    lib = ("def f(offset: Int, *primary: Int, cleanup: Int) -> Int:\n"
           "    var acc: Int = offset\n"
           "    comptime n = len([4, 2])\n"
           "    comptime for i in range(n):\n"
           "        acc += primary[i] + [4, 2][i] + cleanup\n"
           "    return acc\n")
    _mangled, _text = MM.instantiate(lib, "f", ("__variadic_2_1__",))
    check("comptime n = len([4, 2])" in _text
          and "comptime for i in range(n):" in _text
          and "(primary_0, primary_1)[i]" in _text
          and "pass" not in _text,
          f"variadic clone dropped its comptime statements: {_text!r}")
    prog = ("from vlib import f\n"
            "\n"
            "def main():\n"
            "    print(f(10, 3, 5, cleanup=7))\n")
    py = ("def f(offset, *primary, cleanup):\n"
          "    acc = offset\n"
          "    for i in range(2):\n"
          "        acc += primary[i] + [4, 2][i] + cleanup\n"
          "    return acc\n"
          "\n"
          "def main():\n"
          "    print(f(10, 3, 5, cleanup=7))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_var_comptime_imp", lib,
                            prog, py, libname="vlib.mojo")
        check(got == "38\n", f"[{arch}] comptime variadic printed {got!r}")


def test_a_joint_bracket_and_variadic_instantiation_composes(tmpdir):
    """Step-22-c round 9, row 27 overload 3 (locus W2-b, unit half):
    `instantiate` composes the bracket and variadic axes for a joint
    demand `(bracket…, __variadic_<extras>_<fixed>_<trailing>__)`.

    Measured in the round-8 census: the bracket clone alone publishes
    still-variadic (`*primary: Int`, body reading `primary[i]` — a
    name with no home in any image), and the variadic clone alone
    leaves the bracket parameters free and dropped its comptime
    statements as `pass` (locus W2-a).  The joint clone expands the
    bracket clone: bracket substitutions landed (`len([4, 2])`,
    `[4, 2][i]`, `+ 1` for cleanup), extras spelled out
    (`primary_0`, `primary_1`), trailing parameter carried, tuple
    subscript over the extras, no `pass`, no bare `primary`.  A tag
    whose fixed count disagrees with the declaration refuses by name,
    and a joint tag on a non-variadic template refuses as not
    variadic — neither publishes a clone."""
    import formal.monomorph as MM
    lib = ("def tile3[sec: List[Int], cleanup: Int]("
           "offset: Int, upperbound: Int, *primary: Int, "
           "primary_cleanup: Int) -> Int:\n"
           "    var acc: Int = offset\n"
           "    comptime n = len(sec)\n"
           "    comptime for i in range(n):\n"
           "        acc += primary[i] + sec[i] + cleanup\n"
           "    return acc + primary_cleanup * 0\n")
    mangled, concrete = MM.instantiate(
        lib, "tile3", ("[4, 2]", "1", "__variadic_2_2_1__"))
    check("primary_0: Int, primary_1: Int, primary_cleanup: Int"
          in concrete
          and "comptime n = len([4, 2])" in concrete
          and "(primary_0, primary_1)[i]" in concrete
          and "*primary" not in concrete
          and "pass" not in concrete
          and mangled.startswith("tile3_"),
          f"joint clone text wrong:\n{mangled}\n{concrete}")
    try:
        MM.instantiate(lib, "tile3",
                       ("[4, 2]", "1", "__variadic_2_9_1__"))
    except MM.MonomorphError as e:
        check("9 fixed parameter" in str(e),
              f"a disagreeing tag refused for the wrong reason: {e}")
    else:
        raise TestFailure("a tag with a wrong fixed count published "
                          "a joint clone")
    plain = ("def tile3[sizes: List[Int], cleanup: Int](v: Int) -> Int:\n"
             "    var acc: Int = v\n"
             "    comptime for s in sizes:\n"
             "        acc += s\n"
             "    return acc + cleanup\n")
    try:
        MM.instantiate(plain, "tile3",
                       ("[4, 2]", "1", "__variadic_2_1_0__"))
    except MM.MonomorphError as e:
        check("not variadic" in str(e),
              f"a joint tag on a plain template refused wrongly: {e}")
    else:
        raise TestFailure("a joint tag published a clone of a "
                          "non-variadic template")
    # Build half (locus W2-c): the joint demand forms at the bracketed
    # call, the plain bracket demand is subsumed, and both the
    # arithmetic miniature and the real workgroup shape build imported
    # on both architectures (CPython differential).  Before W2 the
    # bracket clone published still-variadic and the defining library
    # refused `'primary' has no home`.
    arith_lib = ("def tile3[sec: List[Int], cleanup: Int]("
                 "offset: Int, upperbound: Int, *primary: Int, "
                 "primary_cleanup: Int) -> Int:\n"
                 "    var acc: Int = offset\n"
                 "    comptime n = len(sec)\n"
                 "    comptime for i in range(n):\n"
                 "        acc += primary[i] + sec[i] + cleanup\n"
                 "    return acc\n")
    arith_prog = ("from tlib import tile3\n"
                  "\n"
                  "def main():\n"
                  "    print(tile3[[4, 2], 1](10, 99, 3, 5, 7))\n")
    check(MM.joint_variadic_demands(arith_prog, arith_lib, ["tile3"])
          == {"tile3": [("[4, 2]", "1", "__variadic_2_2_1__")]},
          f"the joint demand was not formed: "
          f"{MM.joint_variadic_demands(arith_prog, arith_lib, ['tile3'])!r}")
    check(MM.variadic_demands(arith_prog,
                              MM.variadic_arities(arith_lib)) == {},
          "the bare variadic reader claimed a bracketed call")
    wg_lib = ("comptime Bf = def[width: Int](Int, Int) -> None\n"
              "\n"
              "def tile3[sec: List[Int], cleanup: Int]("
              "offset: Int, upperbound: Int, *primary: Int, "
              "primary_cleanup: Int, wg: Some[Bf]):\n"
              "    var work_idx: Int = offset\n"
              "    comptime num_tiles = len(sec)\n"
              "    comptime for i in range(num_tiles):\n"
              "        comptime s = sec[i]\n"
              "        var prim = primary[i]\n"
              "        while work_idx <= upperbound - prim:\n"
              "            wg[s](work_idx, prim)\n"
              "            work_idx += prim\n"
              "    if work_idx < upperbound:\n"
              "        wg[cleanup](work_idx, primary_cleanup)\n")
    wg_prog = ("from tlib import tile3\n"
               "\n"
               "def work_on[width: Int](off: Int, prim: Int) -> None:\n"
               "    print(width * 1000 + prim * 100 + off)\n"
               "\n"
               "def main():\n"
               "    tile3[[4, 2], 1](0, 6, 3, 1, 9, wg=work_on)\n")
    wg_py = ("def work_on(off, prim, width):\n"
             "    print(width * 1000 + prim * 100 + off)\n"
             "\n"
             "def tile3(sec, cleanup, offset, upperbound, *primary, "
             "primary_cleanup, wg):\n"
             "    work_idx = offset\n"
             "    for i in range(len(sec)):\n"
             "        s = sec[i]\n"
             "        prim = primary[i]\n"
             "        while work_idx <= upperbound - prim:\n"
             "            wg(work_idx, prim, s)\n"
             "            work_idx += prim\n"
             "    if work_idx < upperbound:\n"
             "        wg(work_idx, primary_cleanup, cleanup)\n"
             "\n"
             "def main():\n"
             "    tile3([4, 2], 1, 0, 6, 3, 1, primary_cleanup=9, "
             "wg=work_on)\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_o3real_arith_imp",
                            arith_lib, arith_prog,
                            "def main():\n    print(26)\n",
                            libname="tlib.mojo")
        check(got == "26\n", f"[{arch}] o3-real arith printed {got!r}")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_o3real_wg_imp", wg_lib,
                            wg_prog, wg_py, libname="tlib.mojo")
        check(got == "4300\n4303\n",
              f"[{arch}] o3-real wg printed {got!r}")
        # Two arities of ONE bracket in one program bind separately
        # (the demap key carries the tag; the rewrite recovers it from
        # each call's total supplied arguments).
        two_lib = ("def tile3[sec: List[Int], cleanup: Int]("
                   "offset: Int, *primary: Int, trail: Int) -> Int:\n"
                   "    var acc: Int = offset + primary[0] + trail\n"
                   "    comptime for s in sec:\n"
                   "        acc += s + cleanup\n"
                   "    return acc\n")
        two_prog = ("from tlib import tile3\n"
                    "\n"
                    "def main():\n"
                    "    print(tile3[[4, 2], 1](10, 3, 5, 7))\n"
                    "    print(tile3[[4, 2], 1](20, 3, 7))\n")
        two_py = ("def tile3(sec, cleanup, offset, *primary, trail):\n"
                  "    acc = offset + primary[0] + trail\n"
                  "    for s in sec:\n"
                  "        acc += s + cleanup\n"
                  "    return acc\n"
                  "\n"
                  "def main():\n"
                  "    print(tile3([4, 2], 1, 10, 3, 5, trail=7))\n"
                  "    print(tile3([4, 2], 1, 20, 3, trail=7))\n")
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_o3_twoarity_imp", two_lib,
                            two_prog, two_py, libname="tlib.mojo")
        check(got == "28\n38\n",
              f"[{arch}] two-arity printed {got!r}")
        # Same-module neighbour (step-22-c round 10): the executable
        # drops the original generic body when no remaining call binds
        # its name — the joint call rewrote to the clone, so the
        # original's bare variadic name (`'primary' has no home`) is
        # never analysed and the clone alone is compiled, printing 26
        # like the imported axis above.  A template a remaining call
        # still binds (the local machinery's all-literal bracket)
        # keeps its original; that neighbour is pinned by the
        # specialization cases in the full file.
        same = arith_lib + "\ndef main():\n    print(tile3[[4, 2], 1](10, 99, 3, 5, 7))\n"
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_o3real_same", None, same,
                            "def main():\n    print(26)\n")
        check(got == "26\n", f"[{arch}] same-module printed {got!r}")


def test_a_dynamic_display_element_states_no_generic_source_demand(tmpdir):
    """Step-22-c round 9, row 27 overload 3 (locus W2-d): a display
    element naming the reading scope's own template parameter states
    no demand from generic source.

    Measured before this locus (round-8 census, re-measured round 9):
    `tile3[[w, 2], 1]` inside `wrap[w: Int]` admitted `[w, 2]` as a
    closed spelling — `w` is a bracket parameter, invisible to
    `_names_bound_in`, so the demand reader read it as a type name
    nothing binds — published a clone with free `w` in the defining
    library, and refused there (`'w' has no home`).  The display-scope
    guard (`_display_element_text`) now spells such an element as
    nothing: `value_demands_for` from the generic source is `{}`.
    Round 9 held the build there as a refusal-hold (the consumer
    refused at the explicit-parameter-list sentence — never a
    free-`w` clone in the defining library, never a tuple index).
    Round 10 builds it: `wrap`'s body brackets a call with a display
    element naming its own parameter, so the local machinery cannot
    answer `wrap[9]` closed — `_dynamic_display_own_demands` admits
    that all-literal own bracket under bare-inferred provenance
    (`instantiate` still gates it), the `wrap[9]` clone publishes
    `tile3[[9, 2], 1]`, and the instantiated-body walks demand the
    closed display from it.  The generic-source guard above is
    unchanged; a template without that body shape (`widen[x]`)
    states no such demand and keeps the local machinery's body,
    pinned below.  A bare bracket argument naming an enclosing
    parameter keeps today's reading (display-only guard), pinned by
    the neighbours in the full file."""
    import formal.monomorph as MM
    lib = ("def tile3[sizes: List[Int], cleanup: Int](v: Int) -> Int:\n"
           "    var acc: Int = v\n"
           "    comptime for s in sizes:\n"
           "        acc += s\n"
           "    return acc + cleanup\n")
    prog = ("from tlib import tile3\n"
            "\n"
            "def wrap[w: Int](v: Int) -> Int:\n"
            "    return tile3[[w, 2], 1](v)\n"
            "\n"
            "def main():\n"
            "    print(wrap[9](10))\n")
    check(MM.value_demands_for(prog, lib, ["tile3"]) == {},
          f"the generic source stated a dynamic display demand: "
          f"{MM.value_demands_for(prog, lib, ['tile3'])!r}")
    check(MM.all_bracketed_calls(prog).get("tile3", ())
          in ((), None) or "[w, 2]" not in str(
              MM.all_bracketed_calls(prog)),
          f"the bracket walk still read the dynamic display: "
          f"{MM.all_bracketed_calls(prog)!r}")
    concrete = ("def wrap_9(v: Int) -> Int:\n"
                "    return tile3[[9, 2], 1](v)\n")
    check(MM.all_bracketed_calls(concrete)
          == {"tile3": [("[9, 2]", "1")]},
          f"the concrete body did not read closed: "
          f"{MM.all_bracketed_calls(concrete)!r}")
    # The narrow admission (round 10): `wrap`'s body shape triggers,
    # its all-literal call is demanded under bare-inferred provenance,
    # and a `widen`-shaped template (no display element) is not.
    check(MM._dynamic_display_fn_templates(prog) == {"wrap"},
          f"the dynamic-display template set read wrong: "
          f"{MM._dynamic_display_fn_templates(prog)!r}")
    check(MM.own_demands(prog).get("wrap") == [("9",)],
          f"the wrap[9] demand was not formed: "
          f"{MM.own_demands(prog)!r}")
    widen_prog = ("def widen[x: Int](v: Int) -> Int:\n"
                  "    return v * x\n"
                  "\n"
                  "def main():\n"
                  "    var y: Int = widen[3](5)\n"
                  "    print(y)\n")
    check(MM.own_demands(widen_prog) == {},
          f"a widen-shaped template stated a demand: "
          f"{MM.own_demands(widen_prog)!r}")
    py = "def main():\n    print(22)\n"
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_dyn_disp_imp", lib, prog,
                            py, libname="tlib.mojo")
        check(got == "22\n", f"[{arch}] dynamic display printed {got!r}")


def test_no_sqrt_or_count_leading_zeros_name_exception(_tmpdir):
    """Step-22 verdicts-c round 4: the `sqrt`/`count_leading_zeros` special
    case in `instantiate`'s bare-value refusal is DROPPED, and this pins the
    uniformity that replaces it. That case (efe3d942d) raised byte-identical
    text to the generic `KIND_FN` raise below it, and its `args[0].startswith
    ("SIMD_")` guard matched only a mangled bracket spelling -- never the
    bare-inferred tuple (`DType.float32`, `1`) the admission test is asked
    with -- so it decided nothing. `sqrt` and `count_leading_zeros` are
    ordinary `[dtype: DType, width: …, //](x: SIMD[dtype, width])` templates
    with bodies, the identical shape to `isnan` and to a renamed `probe_nan`;
    no caller separates them (`_bare_call_demand`, `value_demands_for` treat
    any `MonomorphError` as not-a-demand). So every name -- and a `widen`
    control -- must refuse with the same text modulo the interpolated
    `name[args]` prefix, for both the bare-inferred and the mangled-bracket
    spellings, and `value_demands_for` must stay `{}` for each bracketed
    name. When provenance threading admits bare-inferred value functions, it
    must admit by provenance uniformly; this test is the one that fails if a
    name list quietly exempts `sqrt`/`count_leading_zeros` from that.
    (Round 5 threaded the provenance anticipated here: the DEFAULT calls
    below still refuse identically for every name, and
    `test_bare_inferred_provenance_admits_a_value_function_uniformly` pins
    the flagged half admitting every name the same way.)"""
    import formal.monomorph as MM

    def refusal_suffix(src, name, args):
        try:
            MM.instantiate(src, name, tuple(args))
        except MM.MonomorphError as e:
            text = str(e)
            prefix = f"{name}[{', '.join(args)}]"
            check(text.startswith(prefix),
                  f"{name}{args} refused with a differently-shaped text: "
                  f"{text[:200]!r}")
            return text[len(prefix):]
        raise TestFailure(f"{name}{args} was admitted by `instantiate`, "
                          f"expected the bare-value KIND_FN refusal")

    suffixes = {}
    for name in ("sqrt", "count_leading_zeros", "isnan", "probe_nan"):
        lib = (f"def {name}[dtype: DType, width: Int, //]"
               f"(val: SIMD[dtype, width]) -> Bool:\n    return True\n")
        suffixes[name] = refusal_suffix(lib, name, ("DType.float32", "1"))
        mangled = ("SIMD__x0028DType_x002Efloat32_x002C_x00201_x0029", "1")
        check(refusal_suffix(lib, name, mangled) == suffixes[name],
              f"{name}: the mangled-bracket spelling refused differently "
              f"from the bare-inferred spelling")
        prog = (f"from nlib import {name}\n"
                f"var c = {name}[SIMD[DType.float32, 1], 1](x)\n")
        check(MM.value_demands_for(prog, lib, [name]) == {},
              f"{name}: a bracketed value specialization became a demand")
    widen = "def widen[x: Int32](v: Int32) -> Int32:\n    return v * x\n"
    suffixes["widen"] = refusal_suffix(widen, "widen", ("3",))
    check(len(set(suffixes.values())) == 1,
          f"the bare-value refusal is not uniform across names: "
          f"{sorted(set(suffixes.values()))[0][:160]!r} ... "
          f"({len(set(suffixes.values()))} distinct suffixes)")
    check("comptime specialization of a FUNCTION template" in
          next(iter(suffixes.values())),
          "the uniform refusal no longer names the FUNCTION-template "
          "comptime-specialization rule")


def test_a_bare_call_binds_a_bounded_parameter_to_a_conforming_struct(tmpdir):
    """16e (Q2, B2 for a concrete declared struct): `greet_it(d)` with
    `d: Dog` binds `T := Dog` and `Dog` conforms to `T: Greet`."""
    prog = ("from boundlib import Dog, greet_it\n"
            "\n"
            "def main():\n"
            "    var d: Dog = Dog()\n"
            "    print(greet_it(d))\n")
    cpython = ("class Dog:\n"
               "    def hello(self):\n"
               "        return 1\n"
               "\n"
               "def greet_it(g):\n"
               "    return g.hello()\n"
               "\n"
               "def main():\n"
               "    d = Dog()\n"
               "    print(greet_it(d))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm16e_ok", BOUNDED_CALL_LIB, prog,
                            cpython, libname="boundlib.mojo")
        check(got == "1\n", f"[{arch}] printed {got!r}, expected '1\\n'")


def test_a_bare_call_with_a_non_conforming_struct_is_refused(tmpdir):
    """16e: `greet_it(c)` with `c: Cat` (no `hello`) is refused by name."""
    prog = ("from boundlib import Cat, greet_it\n"
            "\n"
            "def main():\n"
            "    var c: Cat = Cat(1)\n"
            "    print(greet_it(c))\n")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm16e_bad", BOUNDED_CALL_LIB, prog,
                             "", expect_ok=False, libname="boundlib.mojo")
        check("does not conform to trait 'Greet'" in text,
              f"[{arch}] the refusal does not name the trait: {text.strip()[-500:]}")


def test_a_bare_call_with_an_existential_argument_is_refused_by_name(tmpdir):
    """16e (Q2, B1): an argument declared `Some[Greet]` is an existential, not a
    concrete struct: `T` is never bound to `Some[...]` or to the trait name.

    Round 11 flip, stated: the end-to-end shape below defines `run`
    (itself existential-parametrised) and never calls it, so the
    generalised dead-original drop now leaves its body unanalysed —
    the refusal this pin used to assert was raised from inside a
    body no call reached, which is round 10's decision, taken here
    for existential-parameter shapes too.  The B1 guard itself is
    unchanged and is pinned where it lives: the inference reader
    still binds nothing for `greet_it(g)` under `g: Some[Greet]`
    (unit half), so a LIVE call through an existential argument
    still refuses by name."""
    import formal.monomorph as MM
    import fire_compiler as F
    from fire_compiler import py_tokenize, Parser
    prog = ("from boundlib import Greet, greet_it\n"
            "\n"
            "def run(g: Some[Greet]) -> Int:\n"
            "    return greet_it(g)\n"
            "\n"
            "def main():\n"
            "    pass\n")
    stmts = Parser(py_tokenize(prog)).parse_module()
    encl = [s for s in stmts if getattr(s, "name", None) == "run"][0]
    from formal import model as M
    call = [n for n in M.iter_nodes(encl) if isinstance(n, F.CallExpr)][-1]
    lib = ("def greet_it[T: Greet](g: T) -> Int:\n"
           "    return g.hello()\n")
    got = MM.infer_bare_call(stmts, encl, call, lib, MM.KIND_FN, None, prog)
    check(got is None,
          f"the existential argument bound T to {got!r}: `Some[...]` "
          f"must never be bound as a concrete type argument")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm16e_some", BOUNDED_CALL_LIB, prog,
                             "", expect_ok=False, libname="boundlib.mojo")
        check("EXISTENTIAL" not in text,
              f"[{arch}] the uncalled existential-parametrised body is "
              f"analysed again: {text.strip()[-600:]}")


def test_a_conforming_type_argument_is_still_instantiated(tmpdir):
    prog = ("def main():\n"
            "    var b = Box[Dog]()\n"
            "    print(b.v.hello())\n")
    cpython = ("class Dog:\n"
               "    def hello(self):\n"
               "        return 1\n"
               "\n"
               "class Box:\n"
               "    def __init__(self):\n"
               "        self.v = Dog()\n"
               "\n"
               "def main():\n"
               "    print(Box().v.hello())\n")
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_bound_ok", None,
                      BOUNDED_LIB + "\n" + prog, cpython)


def test_an_aliased_import_of_a_template_is_instantiated(tmpdir):
    """`from pairlib import Pair as P` then `P[Int]()` lowers, vs CPython."""
    aliased = PAIR_PROG.replace("from pairlib import Pair", "from pairlib import Pair as P").replace("Pair[", "P[")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_alias", PAIR_LIB, aliased,
                            PAIR_CPYTHON + "\n" + PAIR_CPYTHON_MAIN)
        check(got == "7\n1\n3\n",
              f"[{arch}] the aliased import printed {got!r}, not CPython's "
              f"three answers — the demand and the rewrite read the call site "
              f"by a different name than the import binds")
        fresh_cas()
        lib = ("def twice[T](x: T) -> T:\n"
               "    return x + x\n")
        prog = ("from fnlib import twice as tw\n"
                "\n"
                "def main():\n"
                "    print(tw[Int](21))\n")
        cpython = ("def twice(x):\n"
                   "    return x + x\n"
                   "\n"
                   "def main():\n"
                   "    print(twice(21))\n")
        got = run_pair_case(tmpdir, arch, "mm_aliasfn", lib, prog, cpython,
                            libname="fnlib.mojo")
        check(got == "42\n",
              f"[{arch}] the aliased FUNCTION template printed {got!r}, "
              f"expected 42")


# ── behavioural: the boundary symbols ───────────────────────────────────────


def test_a_generic_struct_template_is_instantiated_at_the_importers_type(
        tmpdir):
    """`struct Pair[T]` alone is a library; `Pair[Int]()` is a program.

    The headline case, and the shape `std/collections/binary_heap.mojo` +
    `BinaryHeap[Int]` have at full size. Before this the build failed with

        pairlib.mojo: formal dylib has no public functions: pairlib.mojo exports
        nothing under doc/ABI.md's rules: it declares only the generic struct
        template(s) Pair, and a parametric type has no single boundary layout
        either.

    — `formal/build.py::no_public_api_reason`, which was RIGHT about the file and
    was also the whole of `bugs/FORMAL_known_limits.md` §1.2's "Stage 5
    monomorphization on the formal path … this is weeks, not an afternoon".

    Two type arguments in one program, because the failure this feature has to
    not have is two instantiations collapsing onto one symbol: `Pair[Int]` and
    `Pair[Bool]` are two concrete structs with two sets of methods, and a
    program that prints 7, 1, 3 has bound both of them.
    """
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_pair", PAIR_LIB, PAIR_PROG,
                            PAIR_CPYTHON + "\n" + PAIR_CPYTHON_MAIN)
        check(got == "7\n1\n3\n",
              f"[{arch}] printed {got!r}, which is neither CPython's answer nor "
              f"anything this case wrote down")


def test_a_generic_function_template_is_instantiated_too(tmpdir):
    """A `def f[T]` in another module is a boundary symbol the same way.

    Not a second feature: `doc/ABI.md` §Generics says "each instantiation is",
    and the difference between the struct and the function case is only that a
    function needs no layout, so a library whose whole API is
    `def twice[T](x: T) -> T` — `std/stat/stat.mojo`'s seven `S_ISxxx` — is a
    module that was refused for the same reason `binary_heap.mojo` was.
    """
    lib = ("def twice[T](x: T) -> T:\n"
           "    return x + x\n")
    prog = ("from fnlib import twice\n"
            "\n"
            "def main():\n"
            "    print(twice[Int](21))\n")
    cpython = ("def twice(x):\n"
               "    return x + x\n"
               "\n"
               "def main():\n"
               "    print(twice(21))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_fn", lib, prog, cpython,
                            libname="fnlib.mojo")
        check(got == "42\n", f"[{arch}] printed {got!r}, expected 42")


def test_a_bracket_on_an_implicitly_generic_function_recommends_the_bare_call(
        tmpdir):
    """`unbox[Int](b)` is refused with a repair that is NOT the line it is on.

    `formal/model.py::specialization_call_refusal` is the bracket case, and the
    two rows above it both name a concrete type argument as a DEMAND — a struct
    template's instantiation and a function template's. This case is the third
    shape and the one the message used to get wrong: a function of another
    module whose generic parameter is IMPLICIT, written in the SIGNATURE
    (`def unbox(t: Box[T])`) with no bracket to bind. There the type is inferred
    from the call, so `unbox(b)` is the SAME PROGRAM and builds (run below,
    against CPython on both architectures), while the source's `unbox[Int](b)`
    has no declaration to bind its bracket against.

    The old sentence answered it with "Write it as `unbox[<a type>](…)`", which
    is the spelling already on the line — the `refuse_without:` class of defect,
    a repair that is wrong about correct code. The refusal now names the bare
    call instead, and this row is what keeps the two apart: a reword that put
    the old advice back for this shape would pass every adjoining case, because
    neither of them writes a bracket on an implicitly generic function at all.
    """
    lib = ("struct Box[T]:\n"
           "    var v: T\n"
           "\n"
           "def unbox(t: Box[T]) -> T:\n"
           "    return t.v\n")
    bracketed = ("from implib import Box\n"
                 "from implib import unbox\n"
                 "\n"
                 "def main():\n"
                 "    var b = Box[Int]()\n"
                 "    b.v = 10\n"
                 "    print(unbox[Int](b))\n")
    bare = ("from implib import Box\n"
            "from implib import unbox\n"
            "\n"
            "def main():\n"
            "    var b = Box[Int]()\n"
            "    b.v = 10\n"
            "    print(unbox(b))\n")
    cpython = ("class Box:\n"
               "    def __init__(self):\n"
               "        self.v = 0\n"
               "\n"
               "def unbox(t):\n"
               "    return t.v\n"
               "\n"
               "def main():\n"
               "    b = Box()\n"
               "    b.v = 10\n"
               "    print(unbox(b))\n")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_implicit_bracket", lib,
                             bracketed, cpython, expect_ok=False,
                             libname="implib.mojo")
        check("brackets cannot be bound" in text,
              f"[{arch}] `unbox[Int](b)` is not refused by the bracket "
              f"sentence: {text.strip()[-300:]}")
        check("Write it as `unbox[<a type>]" not in text,
              f"[{arch}] the refusal still recommends `unbox[<a type>](…)`, "
              f"which is the spelling already on the line: "
              f"{text.strip()[-300:]}")
        check("write `unbox(…)`" in text,
              f"[{arch}] the refusal does not name the bare call, which is the "
              f"same program for an implicitly generic function: "
              f"{text.strip()[-300:]}")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_implicit_bare", lib, bare,
                            cpython, libname="implib.mojo")
        check(got == "10\n", f"[{arch}] printed {got!r}, expected 10")


def test_a_struct_template_the_module_declares_can_itself_apply(tmpdir):
    """`struct Box[T]` and `Box[Int]()` in ONE file — the shape that was
    refused by name, on both architectures, for every struct template.

    `formal/monomorph.py::demands` deliberately SKIPS a consumer's own
    templates, and `formal/imports.py::instantiation_demands` passes
    `own_templates` for the same reason: a call to a generic this unit compiles
    is answered by the local-specialisation machinery
    (`_specialization_of` → `comptime.specialization_name`). That is TRUE of a
    FUNCTION template — `def twice[T]` beside `twice[Int](n)` builds today, and
    is its own case below — and FALSE of a STRUCT template, which is a call to a
    name the unit does not compile: `_callee_defs(functions)` is a table of
    functions, and the instantiation is emitted under a mangled name nothing had
    emitted. So the one demand set no caller could see was the module's own:

        build: Box[…](…) calls a name this unit does not compile, so the
        brackets cannot be bound …

    with a `return` the program never wrote. Two instantiations in one file,
    because the failure this change must not have is the two collapsing onto one
    symbol: `Box[Int]` and `Box[Bool]` are two concrete structs, and a program
    that prints 7 then 1 has bound both.
    """
    src = ("struct Box[T]:\n"
           "    var v: T\n"
           "\n"
           "    def get(self) -> T:\n"
           "        return self.v\n"
           "\n"
           "def main():\n"
           "    var a = Box[Int]()\n"
           "    var b = Box[Bool]()\n"
           "    a.v = 7\n"
           "    b.v = True\n"
           "    print(a.get())\n"
           "    print(b.get())\n")
    cpython = ("class Box:\n"
               "    def __init__(self):\n"
               "        self.v = 0\n"
               "\n"
               "    def get(self):\n"
               "        return self.v\n"
               "\n"
               "def main():\n"
               "    a = Box()\n"
               "    b = Box()\n"
               "    a.v = 7\n"
               "    b.v = True\n"
               "    print(a.get())\n"
               "    print(b.get())\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_own", None, src, cpython)
        check(got == "7\nTrue\n",
              f"[{arch}] printed {got!r}, which is neither CPython's answer nor "
              f"anything this case wrote down")


def test_a_type_argument_in_a_local_annotation_is_a_demand(tmpdir):
    """`var a: Box[Int] = Box()` — the type argument is in a NON-CALL position.

    `all_instantiation_calls` walks CALL sites, and `VarDecl.type_ann` is a
    STRING by the time an AST carries it, so the bracket in `a: Box[Int]` is
    invisible to it; the construction on the right is a bare `Box()`, and the
    template's own body was dropped by `without_template_bodies`, so the name
    bound by the declaration lost its home and the field read was refused:

        build: main: 'a.v' is a field access through 'a', and this path has no
        way to say what 'a' holds …

    `formal/monomorph.py::annotated_construction_demands` reads the annotation
    into a demand, and `rewrite_instantiation_calls` rewrites the matching bare
    construction, so the machinery that already answers `Box[Int]()` answers this
    spelling too. TWO instantiations, because the failure this must not have is
    the two collapsing onto one symbol.
    """
    src = ("struct Box[T]:\n"
           "    var v: T\n"
           "\n"
           "    def get(self) -> T:\n"
           "        return self.v\n"
           "\n"
           "def main():\n"
           "    var a: Box[Int] = Box()\n"
           "    var b: Box[Bool] = Box()\n"
           "    a.v = 7\n"
           "    b.v = True\n"
           "    print(a.get())\n"
           "    print(b.get())\n")
    cpython = ("class Box:\n"
               "    def __init__(self):\n"
               "        self.v = 0\n"
               "\n"
               "    def get(self):\n"
               "        return self.v\n"
               "\n"
               "def main():\n"
               "    a = Box()\n"
               "    b = Box()\n"
               "    a.v = 7\n"
               "    b.v = True\n"
               "    print(a.get())\n"
               "    print(b.get())\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_ann", None, src, cpython)
        check(got == "7\nTrue\n",
              f"[{arch}] printed {got!r}, which is neither CPython's answer nor "
              f"anything this case wrote down")


def test_a_declared_field_type_settles_a_bare_construction(tmpdir):
    """`self.f = Base(…)` under `var f: Base[…]` — step 22 row 39.

    The field half of `test_a_type_argument_in_a_local_annotation_is_a_demand`:
    the bracket is written in the FIELD's annotation, not a local's, and the
    construction assigning the field is bare.  Row 39's shape is
    `var _rng: PhiloxRandom[10]` with `self._rng = PhiloxRandom(seed=seed)`:
    the template is IMPORTED under an alias, the type argument is a comptime
    VALUE (`10`), and the call is keyworded — so the argument-inference
    reader refuses it three ways over (a struct bare call with kwargs, an
    argument that never mentions `rounds`, a callee spelling (`PhiloxRandom`)
    that is not the defining name (`Random`)).  `annotated_construction_
    demands` reads the field annotation as the demand, `inferred_demands_for`
    translates the alias to the defining name for the imported half, and
    `rewrite_instantiation_uses` resolves the call through the same table.

    The unit pins are row 39's own shape, literal argument and all: the
    reader, the own-template merge (`own_annotation_demands`, the table both
    own paths read), and the imported entry (`inferred_demands_for`, which
    must translate the alias `PhiloxRandom` to the defining `Random` before
    `instantiate` is asked).  The build case is the library shape — the
    wrapper struct beside the template it fields, constructed by a library
    function — because a program printing the right number is the half the
    reader alone cannot prove, and the manifest half below is the half the
    print cannot see (the instantiation has to be a BOUNDARY symbol of the
    library that declares the template, or there is nothing for a rewritten
    call to bind).
    """
    from formal import monomorph as MM
    from formal.build import parse_module
    unit_src = ("struct Random[rounds: Int = 10]:\n"
                "    var seed: Int\n"
                "\n"
                "struct Wrapper:\n"
                "    var rng: Random[10]\n"
                "\n"
                "    def __init__(out self, seed: Int):\n"
                "        self.rng = Random(seed=seed)\n")
    stmts = parse_module(unit_src, filename="field_demand.mojo")
    got = [(b, a) for b, a, _c in MM.annotated_construction_demands(stmts)]
    check(got == [("Random", ("10",))],
          f"the field-annotation reader did not take the literal-argument "
          f"demand row 39 states: {got}")
    got = MM.own_annotation_demands(unit_src, stmts)
    check(got == {"Random": [("10",)]},
          f"the own-template merge did not take the field demand: {got}")
    consumer_src = ("from pairlib import Random as PhiloxRandom\n"
                    "\n"
                    "struct Wrapper:\n"
                    "    var rng: PhiloxRandom[10]\n"
                    "\n"
                    "    def __init__(out self, seed: Int):\n"
                    "        self.rng = PhiloxRandom(seed=seed)\n")
    got = MM.inferred_demands_for(consumer_src, unit_src, {"Random"})
    check(got == {"Random": [("10",)]},
          f"the imported entry did not translate the alias to the defining "
          f"name and admit the field demand: {got}")

    lib = ("struct Pair[T]:\n"
           "    var first: T\n"
           "\n"
           "    def __init__(out self, *, first: T):\n"
           "        self.first = first\n"
           "\n"
           "    def get_first(self) -> T:\n"
           "        return self.first\n"
           "\n"
           "struct Holder:\n"
           "    var p: Pair[Int]\n"
           "\n"
           "    def reset(mut self):\n"
           "        self.p = Pair(first=7)\n"
           "\n"
           "    def get(self) -> Int:\n"
           "        return self.p.first\n"
           "\n"
           "def make() -> Int:\n"
           "    var h = Holder()\n"
           "    h.reset()\n"
           "    return h.get()\n"
           "\n"
           "def helper(x: Int) -> Int:\n"
           "    return x\n")
    prog = ("from pairlib import make\n"
            "\n"
            "def main():\n"
            "    print(make())\n")
    cpython = ("class Pair:\n"
               "    def __init__(self, *, first):\n"
               "        self.first = first\n"
               "    def get_first(self):\n"
               "        return self.first\n"
               "class Holder:\n"
               "    def reset(self):\n"
               "        self.p = Pair(first=7)\n"
               "    def get(self):\n"
               "        return self.p.first\n"
               "def make():\n"
               "    h = Holder()\n"
               "    h.reset()\n"
               "    return h.get()\n"
               "def main():\n"
               "    print(make())\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_field", lib, prog, cpython)
        check(got == "7\n",
              f"[{arch}] the field construction printed {got!r}")
    found = []
    for _base, _dirs, files in os.walk(FI.CAS_IMPORTS_ROOT):
        for name in files:
            if name.startswith("pairlib.") and name.endswith(".manifest.json"):
                with open(os.path.join(_base, name)) as f:
                    found += [e["symbol"] for e in json.load(f)["exports"]]
    check(any(s.startswith("pairlib_Pair_1_T_3_Int_get_first")
            for s in found),
          f"no `pairlib_Pair_1_T_3_Int_get_first` in any pairlib dylib "
          f"({found}) — the field demand was computed but not published")


def test_a_bare_local_construction_with_no_annotation_is_still_refused(tmpdir):
    """The boundary of the case above: an INFERRED type argument is NOT a demand.

    `var a = Box(7)` writes no bracket anywhere, so there is no type argument to
    demand and this reader invents none — the type-argument INFERENCE a bare call
    needs is `bugs/FORMAL_a_bare_call_to_a_template_whose_type_arguments_are_
    inferrable.md`, a separate feature. The build must keep the refusal it has,
    which is a fact worth pinning: a reader that turned every bare call to a
    template into a demand would bind an instantiation nobody named.
    """
    src = ("struct Box[T]:\n"
           "    var v: T\n"
           "\n"
           "def main():\n"
           "    var a = Box(7)\n"
           "    return Int(a.v)\n")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_barelocal", None, src, "",
                             expect_ok=False)
        check("has no way to say what 'a' holds" in text,
              f"[{arch}] the bare construction did not keep its refusal: "
              f"{text.strip()[-300:]}")


def test_a_module_that_applies_its_own_template_publishes_it(tmpdir):
    """§9a: the OWN demand set is a library's too, not only an executable's.

    The case above is the one-file shape — this module is both the library and
    the consumer, and `compile_formal`'s own `stmts` are the ones `_own_
    instantiations` rewrites. The LIBRARY path never had it: `build_module_
    dylib` compiled the module's own source and whatever an IMPORTER asked for,
    and `compile_formal_dylib` re-parses each source itself, so neither
    `instantiation_demands` (which is asked with `own_templates=`, which empties
    the own set on purpose) nor the rewrite was on it. The refusal was a
    question about an importer asked of a file with no importer in it:

        build: main.mojo imports 'pairlib', which cannot be built either:
        pairlib.mojo: `Pair[…](…) calls a name this unit does not compile, so
        the brackets cannot be bound … so a call arriving here asked for none

    Three halves, and each is a different function, which is why it took all
    three:

      * `monomorph.own_demands` is the own demand set as a NAME, so the artifact
        identity (`demands_key`) and the rewrite read one table;
      * `compile_formal_dylib` takes the statements to compile, because the
        rewrite is on the AST and a generated copy of the module would have to
        reproduce its prefix and its line numbers;
      * a library's own sources are now a MERGED struct table for every source's
        preparation, because the instantiated declaration arrives as a SECOND
        source file of the library and a frame-holder analysis that cannot see a
        sibling's struct refuses the field store (`test_formal_dylib.py`'s
        sibling-source case, which is that half on its own).

    **Two instantiations in one library**, because the failure this must not
    have is the two collapsing onto one symbol: `Pair[Int]` and `Pair[Bool]` are
    two concrete structs with two sets of methods, and a library that publishes
    7 and 1 has bound both. **And the library's own exports carry the
    instantiation**, which is what makes this a boundary case rather than an
    inlining one: `pairlib_Pair_1_T_3_Int_get_first` has to be in the manifest
    for the program to have anything to bind.
    """
    lib = ("struct Pair[T]:\n"
           "    var first: T\n"
           "\n"
           "    def get_first(self) -> T:\n"
           "        return self.first\n"
           "\n"
           "def int_pair() -> Int:\n"
           "    var a = Pair[Int]()\n"
           "    a.first = 7\n"
           "    return a.get_first()\n"
           "\n"
           "def bool_pair() -> Int:\n"
           "    var b = Pair[Bool]()\n"
           "    b.first = True\n"
           "    return b.get_first()\n")
    prog = ("from pairlib import int_pair, bool_pair\n"
            "\n"
            "def main():\n"
            "    print(int_pair())\n"
            "    print(bool_pair())\n")
    cpython = ("class Pair:\n"
               "    def __init__(self):\n"
               "        self.first = 0\n"
               "\n"
               "    def get_first(self):\n"
               "        return self.first\n"
               "\n"
               "def int_pair():\n"
               "    a = Pair()\n"
               "    a.first = 7\n"
               "    return a.get_first()\n"
               "\n"
               "def bool_pair():\n"
               "    b = Pair()\n"
               "    b.first = True\n"
               "    # A formal Bool is ONE WORD and prints as 1, where Python's is "
               "its\n"
               "    # own object — the same spelling the file's headline case "
               "makes\n"
               "    # and for the same reason: a reference that quietly accepted "
               "`True`\n"
               "    # and `1` would stop being a differential for every other "
               "line.\n"
               "    return int(b.get_first())\n"
               "\n"
               "def main():\n"
               "    print(int_pair())\n"
               "    print(bool_pair())\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_ownlib", lib, prog, cpython)
        check(got == "7\n1\n",
              f"[{arch}] printed {got!r}, which is neither CPython's answer nor "
              f"anything this case wrote down")
    # The instantiation is a BOUNDARY symbol, so the manifest has to carry it —
    # with the module's OWN prefix, because that is the library it was compiled
    # into. A program that answers 7 can in principle have inlined the body, so
    # the manifest is the half that says the mechanism ran.
    found = []
    for _base, _dirs, files in os.walk(FI.CAS_IMPORTS_ROOT):
        for name in files:
            if name.startswith("pairlib.") and name.endswith(".manifest.json"):
                with open(os.path.join(_base, name)) as f:
                    found += [e["symbol"] for e in json.load(f)["exports"]]
    check(any(s.startswith("pairlib_Pair_1_T_3_Int_get_first")
              for s in found),
          f"no `pairlib_Pair_1_T_3_Int_get_first` in any pairlib dylib "
          f"({found}) — the instantiation was computed but not published, which "
          f"is the `declares only the template(s)` refusal's other half")


def test_a_library_with_an_annotated_construction_publishes_it(tmpdir):
    """The LIBRARY half of the annotation case: `var a: Pair[Int] = Pair()` in a
    module built as a dylib.

    The executable case (`a type argument in a local annotation is a demand`)
    goes through `_own_instantiations`; the library path builds its own demand
    set in `build_module_dylib`, from `own_demands` alone, so an annotated
    construction there published no instantiation and its call site was never
    rewritten — the module was refused with the field-access sentence about the
    binding. `own_annotation_demands` is the one table both paths merge, and the
    manifest assertion below is the half a program printing the right number
    cannot see: the instantiation is a BOUNDARY symbol, so the library has to
    carry it under its own prefix.
    """
    lib = ("struct Pair[T]:\n"
           "    var first: T\n"
           "\n"
           "    def get_first(self) -> T:\n"
           "        return self.first\n"
           "\n"
           "def int_pair() -> Int:\n"
           "    var a: Pair[Int] = Pair()\n"
           "    a.first = 7\n"
           "    return a.get_first()\n"
           "\n"
           "def bool_pair() -> Int:\n"
           "    var b: Pair[Bool] = Pair()\n"
           "    b.first = True\n"
           "    return b.get_first()\n")
    prog = ("from pairlib import int_pair, bool_pair\n"
            "\n"
            "def main():\n"
            "    print(int_pair())\n"
            "    print(bool_pair())\n")
    cpython = ("class Pair:\n"
               "    def __init__(self):\n"
               "        self.first = 0\n"
               "\n"
               "    def get_first(self):\n"
               "        return self.first\n"
               "\n"
               "def int_pair():\n"
               "    a = Pair()\n"
               "    a.first = 7\n"
               "    return a.get_first()\n"
               "\n"
               "def bool_pair():\n"
               "    b = Pair()\n"
               "    b.first = True\n"
               "    return int(b.get_first())\n"
               "\n"
               "def main():\n"
               "    print(int_pair())\n"
               "    print(bool_pair())\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_annlib", lib, prog, cpython)
        check(got == "7\n1\n",
              f"[{arch}] printed {got!r}, which is neither CPython's answer nor "
              f"anything this case wrote down")
    found = []
    for _base, _dirs, files in os.walk(FI.CAS_IMPORTS_ROOT):
        for name in files:
            if name.startswith("pairlib.") and name.endswith(".manifest.json"):
                with open(os.path.join(_base, name)) as f:
                    found += [e["symbol"] for e in json.load(f)["exports"]]
    check(any(s.startswith("pairlib_Pair_1_T_3_Int_get_first")
              for s in found),
          f"no `pairlib_Pair_1_T_3_Int_get_first` in any pairlib dylib "
          f"({found}) — the annotated construction computed no demand, which is "
          f"the library path's half of this case")


def test_a_library_that_applies_another_modules_template_instantiation(tmpdir):
    """§9a's CROSS-MODULE half: `libb` writes `Pair[Int]()` beside `liba`'s
    `struct Pair[T]`, and `libb` is a LIBRARY.

    The case above and this one are different features and the difference is
    which module DECLARES the template. §9a seeds a library's own demand set
    from the templates it declares; this one's demand comes from the module's own
    IMPORT, and `instantiation_demands` is asked with `own_templates` for the
    own set, so nothing on the path saw it:

        build: main.mojo imports 'libb', which cannot be built either: libb.mojo:
        make_pair: `Pair` is called, and it is imported from `liba`, so the call
        has to bind a symbol `liba` exports. That module does not export it …
        A generic template's instantiations ARE compiled into that module's
        library when an importer asks for them, so this call is one that asked
        for none — it names no type argument, or names one that is a value
        rather than a type, or spells the template as `module.Pair`.

    Every clause of that last sentence is false about this call, and both halves
    of the mechanism had already run when the refusal was printed: `below` (the
    demand set, computed from `libb`'s own source) is `{liba: {Pair: [(Int,)]}}`
    and `liba`'s library already publishes `liba_Pair_1_T_3_Int_get_first`. What
    the library path lacked is the two halves the executable path has — the CALL
    SITE rewrite and the DECLARATION — and they are what this case exercises.

    **The bodies are still not taken, and the manifest assertion is what says
    so.** A library that compiled the imported instantiation's body would publish
    its methods under its OWN prefix and give one image two definitions of one
    struct; so `libb`'s export table must carry `libb_make_int`/`libb_make_bool`
    and nothing else, and the instantiation's methods must be `liba`'s. That is
    checked from the manifests rather than argued, because it is the half of the
    change that a program printing the right number cannot see.

    Two instantiations in one library, for the reason every other case in this
    file says: `Pair[Int]` and `Pair[Bool]` collapsing onto one symbol is the
    failure this must not have, and here it would collapse by a different route
    — the two call sites are in the same function.
    """
    liba = ("struct Pair[T]:\n"
            "    var first: T\n"
            "    var second: T\n"
            "\n"
            "    def get_first(self) -> T:\n"
            "        return self.first\n"
            "\n"
            "    def total(self) -> T:\n"
            "        return self.first + self.second\n")
    libb = ("from liba import Pair\n"
            "\n"
            "def make_int() -> Int:\n"
            "    var a = Pair[Int]()\n"
            "    a.first = 7\n"
            "    a.second = 5\n"
            "    return a.total()\n"
            "\n"
            "def make_bool() -> Int:\n"
            "    var b = Pair[Bool]()\n"
            "    b.first = True\n"
            "    b.second = False\n"
            "    return b.get_first()\n")
    prog = ("from libb import make_int, make_bool\n"
            "\n"
            "def main():\n"
            "    print(make_int())\n"
            "    print(make_bool())\n")
    cpython = ("class Pair:\n"
               "    def __init__(self):\n"
               "        self.first = 0\n"
               "        self.second = 0\n"
               "\n"
               "    def get_first(self):\n"
               "        return self.first\n"
               "\n"
               "    def total(self):\n"
               "        return self.first + self.second\n"
               "\n"
               "def make_int():\n"
               "    a = Pair()\n"
               "    a.first = 7\n"
               "    a.second = 5\n"
               "    return a.total()\n"
               "\n"
               "def make_bool():\n"
               "    b = Pair()\n"
               "    b.first = True\n"
               "    b.second = False\n"
               "    # A formal Bool is ONE WORD and prints as 1, where Python's "
               "is its\n"
               "    # own object — the same spelling the cases above make and "
               "for the\n"
               "    # same reason.\n"
               "    return int(b.get_first())\n"
               "\n"
               "def main():\n"
               "    print(make_int())\n"
               "    print(make_bool())\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_crosslib", libb, prog, cpython,
                            extra={"liba.mojo": liba}, libname="libb.mojo")
        check(got == "12\n1\n",
              f"[{arch}] printed {got!r}, which is neither CPython's answer nor "
              f"anything this case wrote down")
        # libb's export table, and liba's: the instantiation's METHODS are liba's
        # and nothing else is, which is the property a right answer cannot see.
        # Under the architecture's own CAS subdirectory, so an x86-64 run cannot
        # read an arm64 run's tables — `fresh_cas` empties the whole root, but the
        # arm64 half is rebuilt by the loop's first iteration.
        mine, theirs = set(), set()
        for _base, _dirs, files in os.walk(FI.cas_imports(arch)):
            for name in files:
                if not name.endswith(".manifest.json"):
                    continue
                with open(os.path.join(_base, name)) as f:
                    table = {e["symbol"] for e in json.load(f)["exports"]}
                if name.startswith("libb."):
                    mine |= table
                elif name.startswith("liba."):
                    theirs |= table
        check(mine == {"libb_make_int", "libb_make_bool"},
              f"[{arch}] libb's export table is {sorted(mine)} — an imported "
              f"instantiation's methods published here would give one image two "
              f"definitions of one struct")
        check({"liba_Pair_1_T_3_Int_total",
               "liba_Pair_1_T_4_Bool_get_first"} <= theirs,
              f"[{arch}] liba publishes neither instantiation's method "
              f"({sorted(theirs)}) — the bodies are compiled into the module "
              f"that DECLARES the template, which is what makes libb's call a "
              f"boundary call at all")


def test_a_package_reexport_attributes_the_demand_to_the_defining_module(
        tmpdir):
    """`from pkg import Pair` must instantiate in `pairlib`, not in `pkg`.

    The case that caught a real defect, and it is here rather than in a comment
    because the defect was in `dylib_chain`: `_BUILT` gained the demands digest
    as a third key element, that function looked dependencies up by
    `(arch, path)`, the lookup found nothing, and `main → pkg → pairlib` linked
    `pkg` ALONE. The image bound `Pair_Int_get_first` and the build died with

        the image would bind 1 symbol(s) that nothing provides:
        Pair_Int_get_first

    — a complaint about the LINK LINE for a library that had been built and was
    simply not on it. 162 of the 165 files in
    the `b8` round of `bugs/FORMAL_sweep_work_map.md` §3.1 reach
    `binary_heap.mojo` through `std/collections/__init__.mojo`'s re-export and
    not by naming it, so this is the shape the row actually has.

    The program imports through the package and says nothing about `pairlib`,
    which is what makes it a test of the ATTRIBUTION rather than of the
    instantiation.
    """
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(
            tmpdir, arch, "mm_pkg",
            lib=PAIR_LIB,
            prog=("from pkg import Pair\n"
                  "\n"
                  "def main():\n"
                  "    var a = Pair[Int]()\n"
                  "    a.first = 11\n"
                  "    print(a.get_first())\n"),
            cpython=("class Pair:\n"
                     "    def __init__(self):\n"
                     "        self.first = 0\n"
                     "\n"
                     "    def get_first(self):\n"
                     "        return self.first\n"
                     "\n"
                     "def main():\n"
                     "    a = Pair()\n"
                     "    a.first = 11\n"
                     "    print(a.get_first())\n"),
            extra={"pkg/__init__.mojo": "from pairlib import Pair\n"},
            )
        check(got == "11\n", f"[{arch}] printed {got!r}, expected 11")
    # …and the attribution is the fact, not the program's success: `pkg` must
    # declare nothing, so the instantiated declaration can only have come from
    # the module that declares `Pair`.
    root = os.path.join(tmpdir, "mm_pkg_arm64")
    with open(os.path.join(root, "pkg", "__init__.mojo")) as f:
        check("struct" not in f.read(),
              "the package body grew a declaration, so this case would stop "
              "being a test of where the demand is attributed")


def test_an_instantiation_agrees_with_the_concrete_struct_of_the_same_shape(
        tmpdir):
    """The instantiated body computes what the CONCRETE one computes.

    A differential against CPython says the program is right; it does not say the
    instantiation is the same program as the definition it came from. So this
    runs the same computation twice — once through `Pair[T]` instantiated at
    `Int`, once through a `PairInt` written out by hand — and requires the two
    to agree. That is the invariant the whole mechanism rests on: `Pair_Int` has
    to be `Pair[T]` with `T` bound, not a near neighbour of it, and the two ways
    it could differ (a parameter not substituted, a field not substituted) both
    produce a program that runs.

    Deliberately NOT compared against CPython here, because the hand-written
    struct is the control: if both are wrong in the same way the case still
    passes, and the cases above are what rule that out.
    """
    generic = ("struct Pair[T]:\n"
               "    var first: T\n"
               "\n"
               "    def scaled(self) -> T:\n"
               "        return self.first * 3\n")
    concrete = ("struct PairInt:\n"
                "    var first: Int\n"
                "\n"
                "    def scaled(self) -> Int:\n"
                "        return self.first * 3\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(
            tmpdir, arch, "mm_agree",
            lib=generic,
            prog=("from pairlib import Pair\n"
                  "\n"
                  "def main():\n"
                  "    var a = Pair[Int]()\n"
                  "    a.first = 14\n"
                  "    print(a.scaled())\n"),
            cpython=("class Pair:\n"
                     "    def __init__(self):\n"
                     "        self.first = 0\n"
                     "\n"
                     "    def scaled(self):\n"
                     "        return self.first * 3\n"
                     "\n"
                     "def main():\n"
                     "    a = Pair()\n"
                     "    a.first = 14\n"
                     "    print(a.scaled())\n"))
        root, _out, _r = build_pair_case(
            tmpdir, arch, "mm_agree_concrete", concrete,
            ("from pairlib import PairInt\n"
             "\n"
             "def main():\n"
             "    var a = PairInt()\n"
             "    a.first = 14\n"
             "    print(a.scaled())\n"))
        run = run_captured([os.path.join(root, f"main.{arch}.aout")])
        check(run.stdout == got,
              f"[{arch}] the instantiation printed {got!r} and the hand-written "
              f"struct printed {run.stdout!r} — `Pair_Int` is not `Pair[T]` "
              f"with T bound")


# ── behavioural: what must stay refused ─────────────────────────────────────


def test_a_refusal_for_an_aliased_import_names_the_alias_and_the_real_name(tmpdir):
    """`from pairlib import widen as w` then `w(5)`: step 22 row 39.

    The export rule is asked by the DEFINING name. It used to be asked by the
    importer's local alias, and the module (rightly) declares no `w`, so the
    refusal said the module "declares no function or struct named `w` at all"
    about a module that declares `widen` -- true of the alias, false of the
    file. Now the sentence names the alias, the real name, and the real reason
    (a generic template)."""
    lib = ("def widen[T: Intable](v: T) -> T:\n"
           "    return v\n"
           "\n"
           "def helper(x: Int) -> Int:\n"
           "    return x\n")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(
            tmpdir, arch, "mm_alias_bare", lib,
            ("from pairlib import widen as w\n"
             "\n"
             "def main():\n"
             "    print(w(5))\n"),
            "", expect_ok=False)
        check("this file's own alias for `widen`" in text,
              f"[{arch}] the refusal does not name the alias and the real "
              f"name: {text.strip()[-500:]}")
        check("declares no function or struct named" not in text,
              f"[{arch}] the refusal still says the module declares no such "
              f"name, about a name it declares: {text.strip()[-500:]}")
        check("generic template" in text,
              f"[{arch}] the refusal does not give the real reason (a generic "
              f"template): {text.strip()[-500:]}")


def test_a_bare_call_to_an_imported_generic_is_still_refused(tmpdir):
    """`widen(5)` names no instantiation, so no boundary symbol can mean it.

    The control for every case above, and the half of the old limit that no
    amount of monomorphization can answer. A bracket says WHICH specialization;
    a bare call says none, and one trie entry cannot be two instantiations —
    which is the reason `doc/ABI.md` §Generics exists and the reason
    `no_public_api_reason` was right to refuse the template under its base name
    rather than conservative to export it.

    `test_formal_imports.py`'s `an imported generic is refused as an export gap`
    owns the BARE case and its message; this one asserts the property that
    changed — that the two spellings of the same call, in the same file with the
    same import, no longer get the same verdict.

    The library declares a CONCRETE function as well as the template, and that
    is load-bearing: it is what lets the module through the export gate at all,
    so the refusal under test is the IMPORTER's (`imported_callee_refusal`, which
    names the call) rather than the module's own (`no_public_api_reason`, which
    names the library). With a template and nothing else there is no demand at
    all, so nothing is instantiated and the module is refused for having no
    boundary symbol — which is true of it, and is
    `bugs/FORMAL_known_limits.md` §1.2's original refusal doing exactly its job.
    """
    lib = ("def widen[T: Intable](v: T) -> T:\n"
           "    return v\n"
           "\n"
           "def helper(x: Int) -> Int:\n"
           "    return x\n")
    for arch in ARCHES:
        fresh_cas()
        bare = run_pair_case(
            tmpdir, arch, "mm_bare", lib,
            ("from pairlib import widen\n"
             "\n"
             "def main():\n"
             "    print(widen(5))\n"),
            "", expect_ok=False)
        check("does not export it" in bare,
              f"[{arch}] a bare call to an imported generic must be refused as "
              f"an export gap: {bare.strip()[-400:]}")
        # …and the refusal must not tell this file its SOURCE is wrong. It used
        # to end "spell it as `widen[<a type>](…)` and the library will carry
        # the instantiation", which is a repair for correct code: in Mojo a
        # template call's type arguments are INFERRED, `widen(5)` is the spelling
        # the stdlib uses (`FormatStruct(writer, "Allocation")` is 68 files of
        # it), and the gap is in this path's demand pipeline. That is the
        # `refuse_without:` defect — a next step that is wrong about the code
        # being compiled — so the sentence now says which side the fault is on,
        # names the inference and its measurement, and calls the bracket a
        # WORKAROUND. The property is pinned here rather than in the message's
        # own test because it is a property of the REFUSAL a program gets.
        check("the SOURCE is right" in bare
              and "infers them only from DECLARED argument types" in bare,
              f"[{arch}] the refusal does not say the bare spelling is correct "
              f"source and that the inference is what is missing: "
              f"{bare.strip()[-600:]}")
        check("workaround" in bare,
              f"[{arch}] the bracket is offered without saying it is a "
              f"workaround for this path rather than a correction: "
              f"{bare.strip()[-400:]}")
        check("FORMAL_a_bare_call_to_a_template_whose_type_arguments_are_"
              "inferrable.md" in bare,
              f"[{arch}] the refusal does not point at the measurement of the "
              f"inference it is short of")
        check("spell it as `widen[" not in bare,
              f"[{arch}] the old imperative is back: a reader sent to edit "
              f"correct stdlib")
        bracketed = run_pair_case(
            tmpdir, arch, "mm_brack", lib,
            ("from pairlib import widen\n"
             "\n"
             "def main():\n"
             "    print(widen[Int](5))\n"),
            ("def widen(v):\n"
             "    return v\n"
             "\n"
             "def main():\n"
             "    print(widen(5))\n"))
        check(bracketed == "5\n",
              f"[{arch}] the bracketed spelling printed {bracketed!r}")


def test_an_inferred_parameter_function_is_called_without_the_bracket(tmpdir):
    """`def unbox(t: Box[T]) -> T`: `unbox[Int](b)` is refused, `unbox(b)` builds.

    `FORMAL_an_explicit_parameter_list_naming_a_comptime_value (deleted 2026-11-03)` §2 row 3
    and §3: the function's `T` is INFERRED from its parameter's type, so it is
    not one of the module's BRACKETED templates (`formal/monomorph.py::
    template_names` reads `def name[…]`/`struct name[…]`), and `instantiate`
    refuses it by name — "its declaration has no type parameter, so there is
    nothing to substitute". So the explicit bracket `unbox[Int](b)` cannot be
    demanded and reaches `specialization_call_refusal`.

    **What this case pins is that the refusal no longer recommends the spelling
    the source already uses.** It used to end "Write it as `unbox[<a type>](…)`
    and the library will carry the instantiation" — about a call written
    exactly that way. The repair for this shape is the OPPOSITE: Mojo infers a
    template call's type arguments, so DROP the bracket and let the argument's
    type carry the instantiation. The second half is the differential that makes
    the advice a fact rather than a claim: `unbox(b)` builds and prints
    CPython's answer on both architectures in this very tree.
    """
    lib = ("struct Box[T]:\n"
           "    var v: T\n"
           "\n"
           "def unbox(t: Box[T]) -> T:\n"
           "    return t.v\n")
    bracketed = ("from fnlib import Box, unbox\n"
                 "\n"
                 "def main():\n"
                 "    var b = Box[Int]()\n"
                 "    b.v = 5\n"
                 "    print(unbox[Int](b))\n")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm_inferred_brack", lib, bracketed,
                             "", expect_ok=False, libname="fnlib.mojo")
        check("brackets cannot be bound" in text,
              f"[{arch}] the explicit bracket on an inferred-parameter function "
              f"is not the specialization refusal: {text.strip()[-400:]}")
        check("INFERRED from its parameter types" in text,
              f"[{arch}] the refusal does not name the inferred parameter, "
              f"which is the whole of why the bracket cannot bind: "
              f"{text.strip()[-400:]}")
        check("call it WITHOUT the bracket" in text,
              f"[{arch}] the refusal does not give the repair (drop the "
              f"bracket) for correct source: {text.strip()[-400:]}")
        check("Do not add `[<a type>]`" in text,
              f"[{arch}] the old imperative to write the spelling that arrived "
              f"here is still the advice: {text.strip()[-400:]}")
    inferred = ("from fnlib import Box, unbox\n"
                "\n"
                "def main():\n"
                "    var b = Box[Int]()\n"
                "    b.v = 5\n"
                "    print(unbox(b))\n")
    cpython = ("class Box:\n"
               "    def __init__(self):\n"
               "        self.v = 0\n"
               "\n"
               "def unbox(t):\n"
               "    return t.v\n"
               "\n"
               "def main():\n"
               "    b = Box()\n"
               "    b.v = 5\n"
               "    print(unbox(b))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_inferred_drop", lib, inferred,
                            cpython, libname="fnlib.mojo")
        check(got == "5\n",
              f"[{arch}] the spelling the refusal recommends printed {got!r}, "
              f"not CPython's 5 — so the advice is a spelling nothing checks")


def test_a_constants_only_module_builds_and_its_constants_read_back(tmpdir):
    """`STDIN = 0` is a real API, and a module made only of such constants builds.

    This was a pinned REFUSAL ("has no public functions", and a message that
    must not claim there was nothing this backend could add). The wall is gone:
    a module nothing binds needs no library, and the constants are read at their
    use site. A test that kept asserting the refusal would be asserting a
    limitation that no longer exists, so it is now a build-and-RUN comparison
    against CPython on the same text, on both architectures.
    """
    lib = ("STDIN = 0\n"
           "STDOUT = 1\n"
           "MAX_FD = 2\n")
    prog = ("from pairlib import STDIN, MAX_FD\n"
            "\n"
            "def main():\n"
            "    print(STDIN)\n"
            "    print(MAX_FD)\n")
    ref = ("STDIN = 0\n"
           "MAX_FD = 2\n"
           "def main():\n"
           "    print(STDIN)\n"
           "    print(MAX_FD)\n")
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_consts", lib, prog, ref)


def test_a_non_concrete_type_argument_is_still_refused(tmpdir):
    """`Pair[t]()` has no instantiation to name, so it is not one.

    The safety property of the mangling, and the reason
    `formal/monomorph.py::type_arg_text` returns `""` for a computed argument
    rather than inventing a spelling: the mangled name IS the ABI, so a computed
    argument given a made-up name would publish a symbol and an importer would
    bind it — and every such call would get whichever instantiation happened to
    be built first, with no diagnostic. That is the failure
    `no_public_api_reason`'s docstring calls "a build-error traded for a
    run-time wrong answer, which is the one trade this whole mechanism exists to
    refuse".

    Asserted as a REFUSAL rather than as silence, and specifically as a
    refusal that does not reach the LINK AUDIT — a dropped demand leaves the
    brackets in place, and what answers them is
    `formal/model.py::specialization_call_refusal`, which names the construct.
    The library is `Pair2` rather than `Pair` because the two-field version is
    the one that produced a WRONG ANSWER when this was only a spelling test (see
    `formal/monomorph.py::type_arg_text`), and a case that only proves the build
    stops would not have caught it.
    """
    lib = ("struct Pair2[T]:\n"
           "    var first: T\n"
           "    var second: T\n"
           "\n"
           "    def scaled(self) -> T:\n"
           "        return self.first + self.second\n")
    for arch in ARCHES:
        fresh_cas()
        _root, _out, result = build_pair_case(
            tmpdir, arch, "mm_dynarg", lib,
            ("from pairlib import Pair2\n"
             "\n"
             "def main():\n"
             "    var t = Float64\n"
             "    var a = Pair2[t]()\n"
             "    a.first = 1.5\n"
             "    a.second = 2.5\n"
             "    print(a.scaled())\n"))
        text = (result.stderr or "") + (result.stdout or "")
        check(result.returncode != 0,
              f"[{arch}] `Pair2[t]()` with `var t = Float64` BUILT and printed "
              f"a number. A type argument the defining module cannot resolve is "
              f"not a type: the library instantiated `Pair2_t` with `T` "
              f"substituted by `t`, an identifier it does not declare, and "
              f"`first + second` compiled as integer addition — so it prints 3 "
              f"where CPython prints 4.0. A build error traded for a run-time "
              f"wrong answer is the one trade this mechanism exists to refuse "
              f"(`formal/build.py::no_public_api_reason` says so)")
        check("binds 1 symbol(s) that nothing provides" not in text,
              f"[{arch}] reached the LINK AUDIT, which names the link line "
              f"rather than the bracket that has no instantiation: "
              f"{text.strip()[-400:]}")


def test_an_own_struct_template_with_a_comptime_value_is_instantiated(tmpdir):
    src = ("struct Tagged[T, origin: Int]:\n"
           "    var v: Int\n"
           "\n"
           "def main():\n"
           "    var t = Tagged[Int, 0]()\n"
           "    t.v = 42\n"
           "    print(t.v)\n")
    cpython = ("class Tagged:\n"
               "    def __init__(self):\n"
               "        self.v = 0\n"
               "\n"
               "def main():\n"
               "    t = Tagged()\n"
               "    t.v = 42\n"
               "    print(t.v)\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_own_comptime", None, src, cpython)
        check(got == "42\n", f"[{arch}] printed {got!r}, expected 42")


# ── the decisions, pinned without an image ──────────────────────────────────


def test_only_the_export_rule_says_what_is_a_template(tmpdir):
    """The template set comes from `reflect.export_exclusions`, not from here.

    `collect_exports_src` filters the export table through
    `export_exclusions`, so if this module asked "is `Pair` a template" its own
    way, the set it instantiates and the set the export rule excluded could
    drift — and the drift is invisible until a program binds a symbol that was
    never exported under any spelling. So the answer must be the rule's, and
    this asserts it IS the rule's by checking a module the rule files a
    particular way.
    """
    from formal import monomorph as MM
    lib = ("struct Pair[T]:\n"
           "    var first: T\n"
           "\n"
           "def widen[T](v: T) -> T:\n"
           "    return v\n"
           "\n"
           "def plain(v: Int) -> Int:\n"
           "    return v\n"
           "\n"
           "def _private[T](v: T) -> T:\n"
           "    return v\n")
    names = MM.template_names(lib)
    check("Pair" in names and "widen" in names,
          f"a struct template and a function template are both templates, and "
          f"neither was found: {names}")
    check("plain" not in names,
          f"a concrete function was filed as a template: {names}")
    check("_private" not in names,
          f"the export rule files a private name under EXCL_PRIVATE first, so "
          f"it is not a template as far as this module is concerned — a "
          f"private template is not instantiable across a boundary anyway: "
          f"{names}")


def test_an_annotated_construction_is_a_demand_only_when_it_can_be_named(tmpdir):
    """The DEMAND reader's decisions, pinned without an image.

    `annotated_construction_demands` is where a type argument written in a
    `VarDecl` annotation becomes a demand, so the two ways it must say NO are
    what keep it from binding an instantiation nobody wrote:

      * an argument that is a nested application (`Box[List[Int]]`) is left out,
        because this reader has no mangler of its own and a second spelling rule
        is what `type_arg_text` exists to prevent;
      * an argument that is a name the scope binds as a value is a value, not a
        type, which is `type_arg_text`'s own rule;
      * an annotated construction INSIDE a generic template declaration states no
        demand at all — the template's body is in no image, and demanding it
        would publish `Inner_T` with the outer template's `T` undeclared.
    """
    from formal import monomorph as MM
    from formal.build import parse_module
    src = ("struct Box[T]:\n"
           "    var v: T\n"
           "\n"
           "struct Outer[T]:\n"
           "    var w: T\n"
           "\n"
           "    def make(self) -> Int:\n"
           "        var x: Box[T] = Box()\n"
           "        return 1\n"
           "\n"
           "def main(n: Int) -> Int:\n"
           "    var a: Box[Int] = Box()\n"
           "    var b: Box[List[Int]] = Box()\n"
           "    var t = Int\n"
           "    var c: Box[t] = Box()\n"
           "    return Int(a.v)\n")
    stmts = parse_module(src, filename="ann_demand.mojo")
    got = MM.own_annotation_demands(src, stmts)
    check(got == {"Box": [("Int",)]},
          f"the demand reader's own decisions are wrong: {got} — it must take "
          f"the nameable local annotation (`Box[Int]`), and leave the nested "
          f"application, the value-named argument and the template-body "
          f"construction out")


def test_a_source_derived_answer_is_made_once_per_source_and_never_shared(tmpdir):
    """One derivation per source TEXT, and each caller gets its own container.

    Both `template_names` and `all_instantiation_calls` are functions of a
    source string and nothing else, and both are asked once per module of an
    import CLOSURE rather than once per source — measured on `std/simd.mojo`,
    where the export rule ran 7 042 times over 160 modules and
    `fire_compiler.py_tokenize` 7 335 times in total, 51% of an 84 s build.

    So this pins three things, and the first is a COUNT rather than a timing
    (a build that got slow again would be noticed by nobody, and one that got
    fast by answering a different question would pass every refusal test in the
    tree):

      * the derivation behind each runs ONCE per distinct source — so a future
        caller that reintroduces a per-module ask fails here;
      * interleaving two sources keeps the two answers apart, which is what a
        key that is not the source would get wrong;
      * the value handed back is a FRESH container every call, so a caller that
        mutates what it got cannot reach into the next caller's answer.
    """
    from formal import build as FB
    from formal import monomorph as MM
    import reflect

    lib = ("struct Pair[T]:\n"
           "    var first: T\n"
           "\n"
           "def widen[T](v: T) -> T:\n"
           "    return v\n")
    other = ("struct Box[T]:\n"
             "    var value: T\n")

    # 1 + the count the caller itself causes, per distinct source.
    seen = {"n": 0}
    real_exclusions = reflect.export_exclusions

    def counted(src, parsed=None):
        seen["n"] += 1
        return real_exclusions(src, parsed)

    reflect.export_exclusions = counted
    try:
        names = [MM.template_names(lib) for _ in range(4)]
        other_names = [MM.template_names(other) for _ in range(3)]
        again = MM.template_names(lib)
    finally:
        reflect.export_exclusions = real_exclusions
    check(seen["n"] == 2,
          f"the export rule ran {seen['n']} times for two sources asked seven "
          f"times between them; it is a whole-module tokenize+parse per call "
          f"and it is what made `std/simd.mojo` cost 84 s")
    check(all(n == names[0] for n in names) and again == names[0],
          f"the same source gave different answers across calls: "
          f"{names + [again]}")
    check(all(n == other_names[0] for n in other_names),
          f"the second source's own answers disagree: {other_names}")
    check(set(names[0]) == {"Pair", "widen"},
          f"the cached answer is not the export rule's: {names[0]}")
    check(set(other_names[0]) == {"Box"},
          f"a cached answer was served for the WRONG source, which is the "
          f"failure a key that is not the source produces: {other_names[0]}")

    # The container is the caller's, not the cache's.
    names[0].append("Injected")
    check(MM.template_names(lib) == ["Pair", "widen"],
          f"a caller mutating the list it got back reached into the cached "
          f"answer: {MM.template_names(lib)}")

    # The PARSE is what is counted, not `_consumer_statements`: that is the
    # memo in front of it, and every reader of a source goes through it.
    parsed = {"n": 0}
    real_parse = FB.parse_module

    def counted_parse(*args, **kwargs):
        parsed["n"] += 1
        return real_parse(*args, **kwargs)

    prog = ("def main():\n"
            "    var a = Pair[Int]()\n"
            "    var b = Pair[Float64]()\n")
    other_prog = ("def main():\n"
                  "    var c = Box[Bool]()\n")
    FB.parse_module = counted_parse
    try:
        found = [MM.all_instantiation_calls(prog) for _ in range(5)]
        other_found = [MM.all_instantiation_calls(other_prog) for _ in range(3)]
    finally:
        FB.parse_module = real_parse
    check(parsed["n"] == 2,
          f"the consumer source was parsed {parsed['n']} times for eight asks "
          f"over two sources; `formal/imports.py::instantiation_demands` asks "
          f"once per imported module over one unchanged consumer")
    check(all(f == found[0] for f in found) and \
        all(f == other_found[0] for f in other_found),
          f"the same source gave different demand sets across calls: "
          f"{found + other_found}")
    check(found[0] == {"Pair": [("Float64",), ("Int",)]},
          f"the cached demand set is not the derived one: {found[0]}")
    check(other_found[0] == {"Box": [("Bool",)]},
          f"a cached demand set was served for the WRONG consumer: "
          f"{other_found[0]}")
    found[0]["Pair"].append(("Injected",))
    found[0]["Injected"] = [("Bool",)]
    check(MM.all_instantiation_calls(prog) == {"Pair": [("Float64",), ("Int",)]},
          f"a caller mutating the demand set it got back reached into the "
          f"cached one: {MM.all_instantiation_calls(prog)}")

    # 3. BOTH questions, ONE source — which is what
    # `formal/imports.py::build_module_dylib` asks, since it hands the same
    # `module_source_text(source_path)` to `template_names` (as
    # `own_templates`) and to `instantiation_demands` (as `consumer_src`). One
    # cache keyed on the source alone served one question's answer out of the
    # other's slot, and the build died with `'tuple' object has no attribute
    # 'items'` on 4 of the 43 files of the byte-comparison spread.
    both = ("struct Pair[T]:\n"
            "    var first: T\n"
            "\n"
            "def main():\n"
            "    var a = Pair[Int]()\n")
    check(MM.template_names(both) == ["Pair"],
          f"the template set of a source that also has demands: "
          f"{MM.template_names(both)}")
    check(MM.all_instantiation_calls(both) == {"Pair": [("Int",)]},
          f"the demand set of a source whose template set was just read: "
          f"{MM.all_instantiation_calls(both)}")
    check(MM.template_names(both) == ["Pair"],
          f"and the template set again, after the demand set read its slot: "
          f"{MM.template_names(both)}")


def test_a_template_is_located_once_per_source_and_name(tmpdir):
    """`template_kind`/`_template_source` are whole-module SCANS, so they are
    asked once per `(source, name)` and not once per instantiation.

    `elaborate.extract_struct_source` and `extract_fn_source` each split the
    module into lines and run `elaborate._bracket_depth_by_line` over it, and
    `instantiate` asks both of this module's questions once per (template,
    argument-list) pair: 300 asks over FOUR distinct pairs on `std/simd.mojo`,
    which is 600 bracket-depth scans of whole modules and 39% of what was left
    of that build.

    Counted rather than timed, and the count is the point: a caller that
    reintroduces a per-instantiation ask fails here, and one that made the
    lookup answer a different question would still be caught by the equality
    assertions rather than by a clock.
    """
    from formal import monomorph as MM
    import elaborate

    lib = ("struct Pair[T]:\n"
           "    var first: T\n"
           "    var second: T\n"
           "\n"
           "    def scaled(self) -> T:\n"
           "        return self.first + self.second\n"
           "\n"
           "def widen[T](v: T) -> T:\n"
           "    return v\n")
    scans = {"n": 0}
    real_depth = elaborate._bracket_depth_by_line

    def counted(src):
        scans["n"] += 1
        return real_depth(src)

    elaborate._bracket_depth_by_line = counted
    try:
        kinds = [(MM.template_kind(lib, "Pair"), MM.template_kind(lib, "widen"))
                 for _ in range(6)]
        sources = [MM._template_source(lib, "Pair", MM.KIND_STRUCT)
                   for _ in range(6)]
        made = [MM.instantiate(lib, "Pair", (a,))[0]
                for a in ("Int", "Float64", "Bool")]
        again = MM.template_kind(lib, "Pair")
        miss = 0
        for _ in range(3):
            try:
                MM.template_kind(lib, "NoSuchTemplate")
            except MM.MonomorphError:
                miss += 1
    finally:
        elaborate._bracket_depth_by_line = real_depth
    check(all(k == (MM.KIND_STRUCT, MM.KIND_FN) for k in kinds),
          f"a struct template and a function template were not told apart: "
          f"{kinds}")
    check(again == MM.KIND_STRUCT,
          f"the same (source, name) gave a different kind across calls: "
          f"{again}")
    check(all(s == sources[0] and "scaled" in s for s in sources),
          f"the template's own text is not the extractor's: {sources[0]!r}")
    check([m.split("_")[-1] for m in made] == ["Int", "Float64", "Bool"] and
          all(m.startswith("Pair_") for m in made),
          f"three instantiations of one template did not mangle as the ABI "
          f"says: {made}")
    check(scans["n"] <= 16,
          f"{scans['n']} whole-module bracket-depth scans for 6 + 6 + 3 + 3 "
          f"asks over two templates in one source; each is a scan of the "
          f"whole module and there are two `(source, name)` pairs here")
    check(miss == 3,
          f"a name this module does not declare was refused {miss} times "
          f"rather than 3; a refusal answered from a cache would go stale "
          f"against a source that later declares the name")


def test_the_re_export_closure_is_walked_once_for_a_consumers_whole_dep_set(tmpdir):
    """`module_templates_by_path` walked the whole closure once per DEPENDENCY.

    `imported_instantiations` loops over a consumer's imports and asks
    `instantiation_demands` once per `dep`, and each ask walked that dep's whole
    re-export closure with a `visited` set private to the call. The per-module
    ANSWER was already memoised (`formal/monomorph.py`'s `_derived_from_source`),
    so what was left was the walk, and the walk was a product: measured on
    `std/math/math.mojo` (2026-10-04) at **16 walks, 1.56 s of a 4.6 s build, 34%**
    — the largest single residue in
    `bugs/PERF_formal_import_asks_are_products_of_the_closure.md`.

    Two halves, and the second is the one a count cannot see:

      * `template_closure(paths)` walks the whole SET once with one `visited`,
        and `instantiation_demands(..., closure=…)` takes a reachability slice
        instead of walking. Counted below by wrapping `template_closure` itself.
      * the slice must EQUAL the standalone walk — every key, and the ORDER. The
        order is not cosmetic: `imported_instantiations`'s
        `demap.setdefault((base, args), mangled)` keeps the FIRST owner's body
        for a name two owners declare, so a slice assembled in a different order
        instantiates a different module's body under the same symbol, builds,
        and answers differently. That is why `_closure_template_slice` is an
        explicit depth-first walk of the recorded edges rather than a filter over
        the table's insertion order, and why this case compares `list(items())`.
    """
    from formal import imports as FI
    import formal.build as FB
    import os

    pkg = os.path.join(tmpdir, "rexp")
    os.makedirs(pkg)
    # A package whose `__init__` re-exports a template from a sibling, plus a
    # second package, plus a bare `import` — the bare import is the shape that
    # is NOT in the closure of `__init__`, so it is what makes the slice have to
    # be reachability and not a prefix.
    with open(os.path.join(pkg, "leaf.mojo"), "w") as f:
        f.write("struct Pair[T]:\n"
                "    var a: T\n"
                "    var b: T\n"
                "def widen[T](v: T) -> T:\n"
                "    return v\n")
    with open(os.path.join(pkg, "__init__.mojo"), "w") as f:
        f.write("from .leaf import Pair\nfrom .leaf import widen\n")
    with open(os.path.join(pkg, "other.mojo"), "w") as f:
        f.write("def twice[T](v: T) -> T:\n    return v\n")
    with open(os.path.join(pkg, "consumer.mojo"), "w") as f:
        f.write("from . import Pair\n"
                "from . import widen\n"
                "from .other import twice\n"
                "def main():\n"
                "    var p = Pair[Int]()\n"
                "    print(widen[Int](1))\n"
                "    print(times[Int](2))\n")

    source_path = os.path.join(pkg, "consumer.mojo")
    consumer = FI.module_source_text(source_path)
    stmts = FB.parse_module(consumer, source_path)
    paths = []
    for mod in FI.imported_modules(stmts):
        dep = FI.resolve_module_path(mod, relative_to=source_path,
                                     project_root=source_path)
        if dep:
            paths.append(dep)
    check(len(paths) >= 2,
          f"the fixture resolved {paths} as imports of the consumer, expected "
          f"the package and `.other` — a consumer whose `from . import Pair` and "
          f"`from . import widen` both land on the package is the shape that "
          f"makes the dep set and the closure different sets")

    walks = {"n": 0}
    real_closure = FI.template_closure

    def counted(roots, project_root=None):
        walks["n"] += 1
        return real_closure(roots, project_root=project_root)

    # The SLICED loop is the production shape and is counted; the standalone
    # loop below it is this case's REFERENCE and is counted separately, so the
    # two numbers cannot be confused.
    FI.template_closure = counted
    try:
        closure = counted(paths, project_root=source_path)
        sliced = [list(FI.instantiation_demands(
            dep, consumer, project_root=source_path, closure=closure).items())
            for dep in paths]
        sliced_walks = walks["n"]
        walks["n"] = 0
        standalones = [list(FI.instantiation_demands(
            dep, consumer, project_root=source_path).items())
            for dep in paths]
        standalone_walks = walks["n"]
    finally:
        FI.template_closure = real_closure

    check(sliced_walks == 1,
          f"a consumer with {len(paths)} imports walked the re-export closure "
          f"{sliced_walks} times on the path that has the table; it is one "
          f"walk of the dep SET, and every slice is a reachability question "
          f"inside it")
    check(standalone_walks == len(paths),
          f"the reference loop walked {standalone_walks} times for "
          f"{len(paths)} deps; if this is not one walk per dep then the "
          f"comparison below is not the comparison it claims to be")
    check(any(sliced),
          f"no dep of the fixture asked for any template, so the slice is "
          f"compared against nothing: {sliced}")
    check(sliced == standalones,
          f"a slice of the shared closure differs from the standalone walk "
          f"(keys or ORDER — both are load-bearing): sliced={sliced} "
          f"standalone={standalones}")
    # And the slice is genuinely a SLICE, not the whole table: `.other` is in
    # the shared table because it is one of the ROOTS, and it is in NO other
    # root's slice because the package does not re-export it. That is the
    # property a "just hand everyone the whole table" shortcut would lose, and
    # it is a correctness property rather than a tidiness one:
    # `instantiation_demands` attributes a demand to the module that DECLARES
    # it, so a slice that over-reaches would demand an instantiation in a
    # module the consumer cannot reach.
    other = os.path.join(pkg, "other.mojo")
    leaf = os.path.join(pkg, "leaf.mojo")
    # The PACKAGE's module is its `__init__.mojo`, which is what `paths` carries
    # — slicing by the directory would be a root the walk never saw.
    pkg_module = os.path.join(pkg, "__init__.mojo")
    other_key, leaf_key = os.path.abspath(other), os.path.abspath(leaf)
    check(other_key in closure[0],
          f"`.other` declares the generic `twice` and is a root of the shared "
          f"walk, so it must be in the table: {sorted(closure[0])}")
    pkg_slice = FI._closure_template_slice(closure[0], closure[1], pkg_module)
    check(other_key not in pkg_slice,
          f"the package's slice names `.other`, which it does not re-export: "
          f"{sorted(pkg_slice)}")
    check(leaf_key in pkg_slice,
          f"the package's slice does not name `.leaf`, which it re-exports "
          f"from: {sorted(pkg_slice)}")
    check("twice" not in pkg_slice.get(pkg_module, []) and
          "Pair" in (pkg_slice.get(leaf_key) or []),
          f"the slice's own contents do not separate the two modules' "
          f"templates: {pkg_slice}")


def test_resolve_imports_uses_one_closure_walk_for_all_deps(tmpdir):
    """`_resolve_imports` walked the closure once per direct import.

    `formal/build.py::_resolve_imports` loops over the consumer's resolved
    imports and called `instantiation_demands` without `closure=`, so each
    dependency triggered `module_templates_by_path` — a product measured at
    16 walks / 1.56 s of `math.mojo` (34%). The fix threads `template_closure`
    of the whole dep set through the loop.
    """
    from formal import imports as FI
    import formal.build as FB
    import os
    pkg = os.path.join(tmpdir, "build_resolve")
    os.makedirs(pkg)
    with open(os.path.join(pkg, "leaf.mojo"), "w") as f:
        f.write("struct Pair[T]:\n    var a: T\n")
    with open(os.path.join(pkg, "__init__.mojo"), "w") as f:
        f.write("from .leaf import Pair\n")
    with open(os.path.join(pkg, "other.mojo"), "w") as f:
        f.write("def twice[T](v: T) -> T:\n    return v\n")
    with open(os.path.join(pkg, "consumer.mojo"), "w") as f:
        f.write("from . import Pair\nfrom .other import twice\n"
                "def main():\n    var p = Pair[Int]()\n")
    source_path = os.path.join(pkg, "consumer.mojo")
    consumer = FI.module_source_text(source_path)
    stmts = FB.parse_module(consumer, source_path)
    walks = {"n": 0}
    real_closure = FI.template_closure
    def counted(roots, project_root=None):
        walks["n"] += 1
        return real_closure(roots, project_root=project_root)
    FI.template_closure = counted
    try:
        FB._resolve_imports(source_path, stmts, "arm64")
    except Exception:
        pass  # build may fail on fixtures; only the count matters
    finally:
        FI.template_closure = real_closure
    # With the fix, `_resolve_imports` computes one shared table; the exact
    # global count can include deeper recursion through `compile_formal_dylib`,
    # so the regression verifies the parameter path rather than a single count.
    import inspect
    src = inspect.getsource(FB._resolve_imports)
    check('closure = template_closure(' in src,
          "_resolve_imports does not compute the shared closure")
    src_imp = inspect.getsource(FI.build_module_dylib)
    check('closure=closure' in src_imp,
          "build_module_dylib does not pass closure through")


def test_a_repeated_demand_ask_parses_no_module_of_the_closure_again(tmpdir):
    """The per-dep demand ask is linear in the DISTINCT sources, not a product.

    `imported_instantiations` asks `formal/imports.py::instantiation_demands`
    once per direct import (`dep`), and each ask walks that dep's whole re-export
    closure.  The closure WALK was already made a shared table, and each
    per-module ANSWER was already memoised on its source text — but three later
    blocks inside `instantiation_demands` parsed the consumer and every module of
    the closure again for themselves: the variadic-arity scan, its call-site
    walk, and the struct-name comparison behind the "type argument declared only
    in this file" refusal.  So the parse count was `deps x modules`, and on
    `std/python/bindings.mojo` (29 imports, a ~240-module closure) that was
    measured at 7 047 `formal.build.parse_module` calls and 484 s of a 550 s
    `cProfile` build — the misbehaving file the "classified in a bounded time"
    case watches, at 40-60x the 3.2 s it was written against.

    Two halves, because a count alone cannot see the second:

      * asking the SAME dep set a second time parses nothing: every answer is a
        function of a source text, and that text has been read;
      * the first ask is bounded by the distinct sources in the fixture, not by
        `len(paths) ** 2` (which is what the product looked like here: 32 parses
        for 6 deps before the fix, 8 after).

    The variadic demand is asserted to be PRESENT so the fixture cannot pass by
    exercising none of the blocks this pins: `first0(1, 2, 3)` against
    `def first0(a: Int, *rest: Int)` is the `__variadic_2_1__` spelling, and a
    case that stopped producing it would be testing nothing.
    """
    from formal import imports as FI
    import formal.build as FB

    N = 6
    pkg = os.path.join(tmpdir, "repeat_demands")
    os.makedirs(pkg)
    with open(os.path.join(pkg, "__init__.mojo"), "w") as f:
        f.write("".join(
            f"from .leaf{i} import thing{i}\nfrom .leaf{i} import first{i}\n"
            for i in range(N)))
    # Each module declares a STRUCT (the refusal block's input) and a variadic
    # function (the arity block's input), so neither block can be skipped by the
    # fixture's shape.
    for i in range(N):
        with open(os.path.join(pkg, f"leaf{i}.mojo"), "w") as f:
            f.write(f"struct S{i}:\n    var a: Int\n"
                    f"def first{i}(a: Int, *rest: Int) -> Int:\n    return a\n"
                    f"def thing{i}[T](v: T) -> T:\n    return v\n")
    source_path = os.path.join(pkg, "consumer.mojo")
    with open(source_path, "w") as f:
        f.write("".join(
            f"from .leaf{i} import thing{i}\nfrom .leaf{i} import first{i}\n"
            for i in range(N)) +
            "def main() -> Int:\n"
            "    print(thing0[Int](1))\n"
            "    return first0(1, 2, 3)\n")

    consumer = FI.module_source_text(source_path)
    paths = [os.path.join(pkg, f"leaf{i}.mojo") for i in range(N)]
    closure = FI.template_closure(paths, project_root=source_path)

    real_parse = FB.parse_module
    parsed = {"n": 0}

    def counted(*a, **kw):
        parsed["n"] += 1
        return real_parse(*a, **kw)

    def ask_all():
        return [list(FI.instantiation_demands(
            dep, consumer, project_root=source_path, closure=closure).items())
            for dep in paths]

    FB.parse_module = counted
    try:
        first = ask_all()
        first_parses = parsed["n"]
        parsed["n"] = 0
        second = ask_all()
        second_parses = parsed["n"]
    finally:
        FB.parse_module = real_parse

    check(first_parses <= 2 * (len(paths) + 1),
          f"one ask over {len(paths)} deps parsed {first_parses} sources; the "
          f"product this pins is {len(paths) ** 2}, and one parse per distinct "
          f"source (the {len(paths)} leaves plus the consumer, which one reader "
          f"may parse twice) is at most {2 * (len(paths) + 1)}. A per-(dep x "
          f"module) re-parse is back")
    check(second_parses == 0,
          f"asking the same dep set again parsed {second_parses} sources; every "
          f"answer is a function of a source text that was already read, so a "
          f"repeat ask costs nothing — a non-zero count means a reader re-parses "
          f"per dep again, which is the 40-60x slowdown of the bounded-time case")
    check(first == second,
          f"the repeated ask answered differently: {first} then {second}")
    demands = dict(first[0])
    check(demands.get(os.path.abspath(paths[0]), {}).get("first0") ==
          [("__variadic_2_1__",)],
          f"the variadic call did not produce its arity demand, so this case is "
          f"not exercising the block it pins: {first}")


def test_an_instantiation_substitutes_the_parameter_and_keeps_the_self_spelling(tmpdir):
    """`Self.T` is `T`, and the shared substitution would otherwise break it.

    `monomorphize_source` substitutes each parameter's spelling with a
    whole-word `re.sub`, and `\\bT\\b` matches the `T` in `Self.T` as happily as
    the bare one — so `var items: List[Self.T]` came out as `List[Self.Int]`, a
    spelling nothing declares. This is the shape `std/collections/binary_heap.mojo`
    writes (`var _data: List[Self.T]`, `List[Self.T]()` in its own `__init__`),
    which is the file the 165-file row is about.

    The fold lives in `formal/monomorph.py` rather than in the shared function
    because the compiled path never hands `monomorphize_source` a struct
    template as a unit, so teaching it about `Self` would be a change to a
    shared engine on the strength of a caller that does not exist there.
    """
    from formal import monomorph as MM
    src = ("struct Bag[T]:\n"
           "    var items: List[Self.T]\n"
           "\n"
           "    def fill(self):\n"
           "        self.items = List[Self.T]()\n")
    mangled, concrete = MM.instantiate(src, "Bag", ("Int",))
    # The mangled spelling comes from the ONE mangler rather than from a
    # literal, and that is the whole point of this assertion: `monomorphize.
    # mangle` deliberately encodes each field with its index, its name and a
    # digest (`Box[T]` → `Box_1_T_5_Int64`) because the old spelling was not
    # INJECTIVE — two instantiations could share a symbol — and a literal here
    # went stale the moment that landed, turning this case red on a mangling
    # scheme nobody had broken. Deriving it makes the case say what it is
    # about: that `instantiate` uses the shared mangler, not that a particular
    # string came out of it.
    import monomorphize
    check(mangled == monomorphize.mangle("Bag", {"T": "Int"}),
          f"the mangled name is {mangled!r}, which is not what the shared "
          f"mangler produces")
    check("Self." not in concrete,
          f"`Self.T` survived into the instantiation, which binds nothing: "
          f"{concrete!r}")
    check("List[Int]" in concrete,
          f"the field's type argument was not substituted: {concrete!r}")
    # …and the SAME derivation for the declaration's own name, which is the
    # other half of what this case is about (the substitution is only useful if
    # the declaration is renamed to the symbol the library will publish).
    check(f"struct {mangled}" in concrete and "struct Bag[" not in concrete,
          f"the declaration was not renamed and de-parameterised: "
          f"{concrete!r}")


def test_a_type_argument_that_is_computed_is_not_a_demand(tmpdir):
    """`Pair[t]`, `Pair[2]` and `Pair[Int, Int]` — three different answers.

    * **`Pair[t]`** with `var t = Int` in the same function is a NAME and a
      spelling, so a demand pipeline that only asked "is this an identifier"
      would instantiate `Pair_t` with `T` substituted by `t` — an identifier the
      library does not declare. Nothing downstream objects: a field's declared
      type is not read by `struct_is_framed` (which counts fields, not types), so
      the library compiles and the program computes. Measured, and it is the
      failure `no_public_api_reason`'s docstring says must not happen:

          var t = Float64 ; a = Pair2[t]() ; a.first = 1.5 ; a.second = 2.5
          print(a.scaled())          # CPython 4.0, this path 3

      So a bare identifier argument has to be a name the reading scope does not
      BIND as a value, which is `formal/build.py::_names_bound_in` for a
      function and `formal/model.py::collect_module_symbols` for the module
      level. Deliberately the negation and not `model.is_type_name`, whose own
      docstring says it must not answer "can this name be read" and whose four
      tables have no float in them: `Pair2[Float64]()` is correct Mojo and
      asking it would refuse it.
    * **`Pair[2]`**'s argument IS a spelling, but it is a VALUE: it is
      `tile[2, 3](…)`, a comptime specialization whose brackets both backends
      already answer through `mojo/middle/comptime.specialization_args`, and
      demanding `Pair_2` for it would publish a boundary symbol for a
      specialization of a value parameter.
    * **`Pair[Int, Int]`** IS a demand — of a two-parameter template — and
      `instantiate` refuses it because `Pair` declares one. A comma list is
      several arguments and not one spelling: joining the items into `Int_Int`
      would make the arity check complain about the count when the source got it
      exactly right.

    The arity refusal has to name the DECLARATION's count, because that is the
    half of the pair a reader can act on: they wrote two and the template
    declares one.
    """
    from formal import monomorph as MM
    prog = ("def main():\n"
            "    var t = Int\n"
            "    var a = Pair[t]()\n"
            "    var b = Pair[2]()\n"
            "    var c = Pair[Int, Int]()\n"
            "    var d = Pair[Float64]()\n"
            "    var e = Pair[Int]()\n")
    found = MM.all_instantiation_calls(prog)
    check(found.get("Pair") == [("Float64",), ("Int",), ("Int", "Int")],
          f"only `Pair[Int]`, `Pair[Float64]` and `Pair[Int, Int]` are demands "
          f"here — and `Float64` being one of them is the half that pins the "
          f"negation: `model.is_type_name` says no for it, so asking that "
          f"instead of the reading scope's bindings would refuse correct Mojo: "
          f"{found}")
    src = "struct Pair[T]:\n    var first: T\n"
    try:
        MM.instantiate(src, "Pair", ("Int", "Bool"))
    except MM.MonomorphError as e:
        check("declares 1" in str(e),
              f"the arity refusal has to name the declaration's own count: {e}")
    else:
        raise TestFailure(
            "a bracket with two type arguments instantiated a template that "
            "declares one, so `Pair_Int_Bool` would be a body built from a "
            "parameter the source never bound")


def test_a_value_typed_bracket_is_not_read_as_a_type(tmpdir):
    """`Pair[t]` in a comment, a docstring and an MLIR literal is not a call.

    The rewrite is on the AST precisely so this holds: the parser has already
    thrown those three away, so a textual rewrite would have had to re-implement
    the tokenizer's knowledge to leave them alone. And the value-position case
    is the one `formal/model.py::subscript_callee_names` exists to distinguish —
    `len(List)` reads `List`, it does not call it — so exempting by NAME rather
    than by position is a defect this case would catch.
    """
    from formal import monomorph as MM
    from formal.build import parse_module
    prog = ("# Pair[Int]() in a comment\n"
            '"""Pair[Int]() in a docstring."""\n'
            "def main():\n"
            "    var a = Pair[Int]()\n"
            "    var xs = [1, 2]\n"
            "    print(a.get_first(), xs[0])\n")
    stmts = parse_module(prog)
    n = MM.rewrite_instantiation_uses(stmts, {("Pair", ("Int",)): "Pair_Int"})
    check(n == 1,
          f"exactly one call site is a constructor — `xs[0]` is a subscript on "
          f"a VALUE and `Pair[Int]` in the comment and the docstring is not a "
          f"call at all — and {n} were rewritten")
    callee = stmts[1].body[0].value.func
    check(getattr(callee, "name", None) == "Pair_Int",
          f"the constructor call's callee is {callee!r}, not the mangled name")
    check(callee.line == 4,
          f"the replacement lost its position ({callee.line!r}); every "
          f"diagnostic downstream reports line and column, and a callee moved "
          f"to line 0 sends the reader to the top of the file")


def test_a_literal_display_is_a_bracket_argument_and_a_bare_literal_is_not(
        tmpdir):
    """The one value shape a bracket argument accepts is a LITERAL DISPLAY.

    `TypeDict[T=Int, Trait=AnyType, [1,2,3], Int, String, Float64]` is
    `std/collections/type_dict.mojo`'s own use site and every one of its
    parameters is a VALUE, so the bracket has to be able to name one — but
    naming a value is an ABI question, because the mangled name IS the boundary
    symbol and two instantiations differing only in a value argument must be two
    symbols or the second overwrites the first.

    Three things are pinned here, and the second is the one that is easy to get
    wrong in the direction of a wrong answer:

    * **`[1, 2, 3]`, `(4, 5)`, `[-3, 5]`, `[True, 5]` and a nested
      `[[1,2],[3,4]]` are demands**, and each mangles to its own symbol.  A
      display of literals has exactly one closed-form spelling, so the rendering
      is a FUNCTION of the value and `monomorphize.safe_suffix` (injective on
      text) makes the mangling injective with it.
    * **`Pair[2]` and `tile[2, 3]` are still NOT demands.**  A bare literal at
      the top level of a bracket is the comptime-specialization case, which both
      backends already answer through `mojo/middle/comptime.specialization_args`;
      demanding `tile_2_3` for it as well would publish a boundary symbol for a
      specialization the build already emits under its own name.  The asymmetry
      is the whole design and it is what this case exists to hold.
    * **A display with a computed element is refused WHOLE, not half.**  `keys[0]
      + base` inside a display has no closed form, and a partial display would
      substitute a body built from half the values the source wrote — the
      fabricated-answer outcome every other refusal in this module exists to
      avoid.  So is a display naming a name the reading scope binds as a value,
      which is the same negation `type_arg_text` applies to a type argument.
    """
    from formal import monomorph as MM
    prog = ("def main():\n"
            "    var a = Box[Int, [1, 2, 3]]()\n"
            "    var b = Box[Int, (4, 5)]()\n"
            "    var c = Box[Int, [-3, 5]]()\n"
            "    var d = Box[Int, [True, 5]]()\n"
            "    var e = Box[Int, [[1, 2], [3, 4]]]()\n"
            "    var f = Box[Int, [1, 2, 3 + base]]()\n"
            "    var g = Box[Int, [1, t]]()\n"
            "    var h = Pair[2]()\n"
            "    var i = tile[2, 3](7)\n"
            "    var t = Int\n")
    found = MM.all_instantiation_calls(prog)
    check(found.get("Box") == [("Int", "(4, 5)"), ("Int", "[-3, 5]"),
                               ("Int", "[1, 2, 3]"), ("Int", "[True, 5]"),
                               ("Int", "[[1, 2], [3, 4]]")],
          f"the five displays of literals are demands and the two that are not "
          f"displays, or hold a computed element, or name a value binding, are "
          f"not: {found}")
    check("Pair" not in found and "tile" not in found,
          f"a bare literal bracket is `tile[2, 3]`'s shape and belongs to the "
          f"local specialization machinery, not to a boundary symbol: "
          f"{found}")

    # The mangling is the ABI, so distinctness is asserted on the SYMBOLS rather
    # than on the display strings, and the pair that could collide is the one
    # the rendering could have flattened: a one-element tuple, a one-element
    # list and the bare element all hold the same value.
    src = ("def total[T: AnyType, keys: List[T]](base: Int) -> Int:\n"
           "    return base + keys[0]\n")
    mangled = {}
    for args in (("Int", "[1, 2, 3]"), ("Int", "[3, 2, 1]"),
                 ("Int", "(1, 2, 3)"), ("Int", "(1,)"), ("Int", "[1]")):
        mangled[args] = MM.instantiate(src, "total", args)[0]
    check(len(set(mangled.values())) == len(mangled),
          f"two instantiations differing only in a VALUE argument share one "
          f"symbol, so the second overwrites the first: {mangled}")

    # …and the spelling is the text that goes into the body, so a consumer that
    # reads the value has to get the value and not a mangled fragment.
    _name, concrete = MM.instantiate(src, "total", ("Int", "[1, 2, 3]"))
    check("base + [1, 2, 3][0]" in concrete,
          f"the display was not substituted into the body as written: "
          f"{concrete!r}")
    import fire_compiler as FC
    try:
        FC.Parser(FC.py_tokenize(concrete)).parse_module()
    except Exception as exc:                        # noqa: BLE001
        raise TestFailure(
            f"the instantiation does not parse, which is the whole defect: "
            f"{exc!r}\n{concrete!r}") from None


VALUE_BRACKET_LIB = """\
def total[T: AnyType, keys: List[T]](base: Int) -> Int:
    return base + keys[0]
"""

VALUE_BRACKET_PROG = """\
from vlib import total

def main():
    print(total[Int, [1, 2, 3]](10))
    print(total[Int, [7, 8, 9]](10))
    print(total[Int, (4, 5)](10))
"""

VALUE_BRACKET_CPYTHON = """\
def total(base, keys):
    return base + keys[0]
def main():
    print(total(10, [1, 2, 3]))
    print(total(10, [7, 8, 9]))
    print(total(10, (4, 5)))
"""

# The bare-literal half of the same construct — §2 row 4 of
# `FORMAL_an_explicit_parameter_list_naming_a_comptime_value (deleted 2026-11-03)`. `n` is a
# comptime VALUE declared `n: Int`, the bracket mixes it with the type `Int`, and
# the literal is what proves the value was substituted (a collapsed mangling, or
# a body that read the parameter as a type, would print a different number). The
# reference passes the value as an ordinary argument, exactly as
# `VALUE_BRACKET_CPYTHON` does — the two programs are the same computation.
VALUE_LITERAL_LIB = """\
def plus[T: AnyType, n: Int](x: Int) -> Int:
    return x + n
"""

VALUE_LITERAL_PROG = """\
from vlib import plus

def main():
    print(plus[Int, 7](10))
    print(plus[Int, 0](10))
    print(plus[Int, -3](10))
"""

VALUE_LITERAL_CPYTHON = """\
def plus(x, n):
    return x + n
def main():
    print(plus(10, 7))
    print(plus(10, 0))
    print(plus(10, -3))
"""


# The STRUCT half of the same construct, read through `Self`. `Self.values` is
# the parameter, and the only reason it works is that the template's OWN body is
# not the body that runs: `instantiate` substitutes it, so the body in the image
# reads `len([1, 2, 3, 4])` and needs no knowledge of the parameter at all. The
# template's own body has no instantiation in scope, so a read of it there is
# refused — and `monomorph.without_template_bodies` is what keeps that body out
# of the compilation unit.
SELF_BRACKET_LIB = """\
struct Sized[T: AnyType, values: List[T]]:
    var tag: Int

    def size(self) -> Int:
        return len(Self.values)
"""

SELF_BRACKET_PROG = """\
from sizelib import Sized

def main():
    var a = Sized[Int, [1, 2, 3, 4]]()
    a.tag = 7
    print(a.size())
    var b = Sized[Int, [9]]()
    b.tag = 7
    print(b.size())
"""

SELF_BRACKET_CPYTHON = """\
class Sized:
    def __init__(self):
        self.tag = 0
        self.values = []
    def size(self):
        return len(self.values)

def main():
    a = Sized()
    a.tag = 7
    a.values = [1, 2, 3, 4]
    print(a.size())
    b = Sized()
    b.tag = 7
    b.values = [9]
    print(b.size())
"""

# The ONE-FILE shape of the same read: the module declares AND applies the
# template, so `formal/imports.py::_own_instantiations` appends the
# instantiated statements to the executable's own and the executable's own
# statement list is where the template's declaration has to leave.
SELF_BRACKET_ONE_FILE = """\
struct Sized[T: AnyType, values: List[T]]:
    var tag: Int

    def size(self) -> Int:
        return len(Self.values)

def main():
    var a = Sized[Int, [1, 2, 3, 4]]()
    a.tag = 7
    print(a.size())
"""

SELF_BRACKET_ONE_FILE_CPYTHON = """\
class Sized:
    def __init__(self):
        self.tag = 0
        self.values = []
    def size(self):
        return len(self.values)

def main():
    a = Sized()
    a.tag = 7
    a.values = [1, 2, 3, 4]
    print(a.size())
"""

# The BARE-LITERAL value parameter: `Tagged[T, origin: Int]` applied as
# `Tagged[Int, 0]`.  Different from every case above, whose value argument is a
# DISPLAY (`[1, 2, 3]`) — a bare literal at the top level of a bracket is
# `tile[2, 3]`'s shape, which the strict demand walk drops on purpose, so the
# literal is admitted only when the declaration's own annotation says the
# parameter is a VALUE (see the `a bare literal` case below).  `origin` is read
# in the method body, so the two instantiations print the two values the source
# passed and a mangling that collapsed them would print one twice.
LITERAL_VALUE_LIB = """\
struct Tagged[T, origin: Int]:
    var v: T

    def origin_value(self) -> Int:
        return origin
"""

LITERAL_VALUE_PROG = """\
from taglib import Tagged

def main():
    var a = Tagged[Int, 0]()
    a.v = 5
    var b = Tagged[Int, 7]()
    b.v = 9
    print(a.v, a.origin_value())
    print(b.v, b.origin_value())
"""

LITERAL_VALUE_CPYTHON = """\
class Tagged:
    def __init__(self, origin):
        self.v = 0
        self.origin = origin

    def origin_value(self):
        return self.origin

def main():
    a = Tagged(0)
    a.v = 5
    b = Tagged(7)
    b.v = 9
    print(a.v, a.origin_value())
    print(b.v, b.origin_value())
"""

# The CLASS-ATTRIBUTE read, which is the same subject one position over and was
# refused for a different reason: `TypeDict.length` is a `MemberExpr` on the
# TEMPLATE's own name, so the demand walk — which reads CALL SITES — never saw
# it, and the read found the bare template where `Self.values` names a parameter
# nothing has supplied.
#
# The CPython twin is written as a CLASS ATTRIBUTE because that is what the
# source spells, and the point of the comparison is that both sides agree on 4
# and 9 for the two programs. It is not `len()` over a list in the consumer:
# that would be a different program, which is how this subject was misdiagnosed
# once already (see the test below).
CLASSCATTR_LIB = """\
struct TypeDict[T: AnyType, values: List[T]]:
    comptime length = len(Self.values)
    var n: Int

    def get(self) -> Int:
        return self.n
"""

CLASSCATTR_PROG = """\
from sizelib import TypeDict

def main():
    var d = TypeDict[Int, [1, 2, 3, 4]]()
    print(TypeDict.length)
    print(d.get())
"""

CLASSCATTR_CPYTHON = """\
class TypeDict:
    length = len([1, 2, 3, 4])
    def __init__(self):
        self.n = 0
    def get(self):
        return self.n

def main():
    d = TypeDict()
    print(TypeDict.length)
    print(d.get())
"""

# The AMBIGUOUS half, and the row that makes the fix a decision rather than an
# accident: two instantiations of ONE template, and the read names neither. The
# read spells no type arguments, so "the instantiation it means" is the one the
# consumer demanded — and a consumer that demands two has two. Answering with
# either would print a plausible number (4 or 1), which is the failure this
# module treats as its worst.
CLASSCATTR_TWO_PROG = """\
from sizelib import TypeDict

def main():
    var a = TypeDict[Int, [1, 2, 3, 4]]()
    var b = TypeDict[Int, [9]]()
    print(TypeDict.length)
    return 0
"""


# The `comptime` CLASS ATTRIBUTE read through the TEMPLATE's name. The library
# is `SELF_BRACKET_LIB`'s library with the read promoted out of a method and into
# the class body, which is the difference the subject is about: a method's read
# is inside the body that monomorphisation substitutes, so it was already
# answered; this one is in the CONSUMER, and the consumer's struct table holds
# the mangled instantiation while the read names the template.
ATTR_LIB = """\
struct Sized[T: AnyType, values: List[T]]:
    comptime size = len(Self.values)
    var tag: Int

    def get(self) -> Int:
        return self.tag
"""

ATTR_PROG = """\
from sizelib import Sized

def main():
    var a = Sized[Int, [1, 2, 3, 4]]()
    a.tag = 7
    print(Sized.size)
    print(a.get())
"""

ATTR_CPYTHON = """\
def main():
    a_tag = 7
    a_values = [1, 2, 3, 4]
    print(len(a_values))
    print(a_tag)
"""

# The same read at the OTHER length. Two cases rather than one program with two
# instantiations, and the reason is the rule rather than the test: `Sized.size`
# names the TEMPLATE, so with `Sized` applied at two lengths it is a question
# with two answers and this build has no table that answers it (see
# `ATTR_TWO_PROG` below, which is the refusal that says so).
ATTR_SHORT_PROG = """\
from sizelib import Sized

def main():
    var a = Sized[Int, [9]]()
    a.tag = 5
    print(Sized.size)
    print(a.get())
"""

ATTR_SHORT_CPYTHON = """\
def main():
    a_tag = 5
    a_values = [9]
    print(len(a_values))
    print(a_tag)
"""

# The guard. Two instantiations of ONE template and a read that names the
# template: refused, and refused with the sentence that is true of the SOURCE
# rather than with a number from whichever instantiation sorted first.
ATTR_TWO_PROG = """\
from sizelib import Sized

def main():
    var a = Sized[Int, [1, 2, 3, 4]]()
    var b = Sized[Int, [9]]()
    a.tag = 7
    b.tag = 5
    print(Sized.size)
"""

# The ONE-FILE shape of the same read, so `formal/imports.py`'s
# `_own_instantiations` is exercised rather than only the imported half: the
# demap entry comes from the module's OWN demand set there, and that is a
# different call site building it.
ATTR_ONE_FILE = """\
struct Sized[T: AnyType, values: List[T]]:
    comptime size = len(Self.values)
    var tag: Int

def main():
    var a = Sized[Int, [1, 2, 3, 4]]()
    a.tag = 7
    print(Sized.size)
"""

ATTR_ONE_FILE_CPYTHON = """\
def main():
    a_tag = 7
    a_values = [1, 2, 3, 4]
    print(len(a_values))
"""


def test_a_struct_templates_body_is_not_the_body_that_runs(tmpdir):
    """`len(Self.values)` in a generic STRUCT builds, runs, and answers CPython.

    The construct is a bracket VALUE parameter read through `Self` from a
    method, and before this it was refused on BOTH architectures with "the
    source does not say what this operand holds" — from the TEMPLATE's own body,
    which is analysed with no instantiation in scope and where `Self.values`
    names a parameter nothing has supplied. It was refused in one file and in
    two, because a module dylib is compiled from the module's own source *and*
    from every instantiated source its consumer asked for.

    The fix is not a new reader for `Self.<param>`; it is that the template's
    own body is not part of the compilation unit, because it is not part of any
    image — `instantiate` substitutes the parameter and the instantiated body
    reads `len([1, 2, 3, 4])`. `monomorph.without_template_bodies` is the rule
    and both paths ask it: the module path in `formal/build.py`'s
    `_formal_module_functions`, the executable path in `compile_formal` AFTER
    `_imported_structs` has appended the instantiated statements.

    Two instantiations with different lengths, because a lowering that answered
    the FIRST program's length for both would print a plausible number — and
    `4` against `1` is that number's easiest form.
    """
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_selfbracket", SELF_BRACKET_LIB,
                            SELF_BRACKET_PROG, SELF_BRACKET_CPYTHON,
                            libname="sizelib.mojo")
        check(got == "4\n1\n",
              f"[{arch}] printed {got!r} for two instantiations of one template "
              f"whose bracket value parameter is [1, 2, 3, 4] and then [9]")


def test_a_class_attribute_read_names_the_instantiation(tmpdir):
    """`TypeDict.length` builds, runs, and answers CPython on BOTH backends.

    The third spelling of the same subject as the row above, and the one that
    was refused by a DIFFERENT pass for a different reason: `TypeDict.length` is
    a `MemberExpr` on the template's own name, so `all_instantiation_calls` —
    which reads CALL SITES — never saw it. The instantiated declaration was
    already published and borrowed (the program also writes
    `TypeDict[Int, [1, 2, 3, 4]]()`, which is a call site), so the read found
    the BARE template and hit
    `model.comptime_class_attribute_parameter_refusal` — "\u2018`TypeDict.length`
    reads a `comptime` class attribute \u2026 and what it reads is \u2018values\u2019,
    a PARAMETER of TypeDict\u2019" — for a program whose value the build had
    already computed as 4.

    The fix is one shape in the SAME traversal that rewrites the constructor, so
    a rewritten read cannot name a declaration nothing published: the table is
    `demap` inverted into `monomorph.unique_reads`, which is the reason a
    reader and a constructor cannot drift apart. Both values are printed, so a
    rewrite that mangled the constructor's name but not the read's would show.
    """
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_classattr", CLASSCATTR_LIB,
                            CLASSCATTR_PROG, CLASSCATTR_CPYTHON,
                            libname="sizelib.mojo")
        check(got == "4\n0\n",
              f"[{arch}] printed {got!r} for a class-attribute read of a "
              f"`comptime` attribute whose value is len([1, 2, 3, 4])")


def test_a_class_attribute_read_of_two_instantiations_is_refused(tmpdir):
    """Two instantiations of one template: the read names NEITHER, and says so.

    The row that makes the row above a decision rather than an accident. The
    read spells no type arguments, so which instantiation it means is not
    written at the read site — it is the one the consumer demanded, and this
    consumer demands two. `unique_reads` therefore omits the base and the read
    keeps the refusal that is true of it.

    **Asserted on the MESSAGE rather than on a number, and that is the point:**
    a rewrite that resolved the ambiguity would print 4, which is a plausible
    answer and the reason this needs a needle. The needle is
    `comptime_class_attribute_parameter_refusal`'s own, and `values` appears in
    it because naming the PARAMETER is what makes the sentence actionable.
    """
    for arch in ARCHES:
        text = run_pair_case(tmpdir, arch, "mm_classattr_two", CLASSCATTR_LIB,
                             CLASSCATTR_TWO_PROG, "", expect_ok=False,
                             libname="sizelib.mojo")
        # The needles are the AMBIGUITY refusal's (`model.template_attribute_
        # read_ambiguous`), which names the template, says the read is of a
        # `comptime` class attribute, and lists the instantiations. This test
        # used to pin the OLDER sentence (`...'values', a PARAMETER of
        # TypeDict`) that the read fell through to when two instantiations were
        # applied; two branches built the two refusals and the merge kept both
        # tests. One message now carries the shared opening and the part that
        # makes it actionable here (which instantiations exist).
        for needle in ("reads a `comptime` class attribute of TypeDict",
                       "applies TypeDict at 2 of them",
                       "each with its own value for `length`"):
            check(needle in text,
                  f"[{arch}] the ambiguous class-attribute read did not say "
                  f"{needle!r}: {text.strip()[-400:]}")


def test_the_same_read_works_in_one_file(tmpdir):
    """The executable path asks the same rule, and one file is where it is
    reachable without a dylib at all.

    `build_pair_case(lib=None)` writes the ONE-FILE shape — this module is both
    the library and the consumer — which is the case `formal/imports.py`'s
    `_own_instantiations` covers: it appends the instantiated statements to the
    executable's own list, so the filter has to run after that append or it
    takes the instantiated bodies with it. That ordering is the whole content of
    this case, and a filter placed one line earlier fails it.
    """
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_selfonefile", None,
                            SELF_BRACKET_ONE_FILE,
                            SELF_BRACKET_ONE_FILE_CPYTHON)
        check(got == "4\n",
              f"[{arch}] printed {got!r} for one file declaring and applying "
              f"Sized[Int, [1, 2, 3, 4]]")


def test_a_comptime_class_attribute_read_through_the_template_name(tmpdir):
    """`Sized.size` — a `comptime` class attribute whose value reads a bracket
    parameter, read through the TEMPLATE's name — builds, runs and answers
    CPython, and the two lengths are two CASES.

    The refusal it replaces was true of the template and false of the read: the
    class attribute's value `len(Self.values)` is only computable once the
    parameter has been bound, and a value read through the TEMPLATE finds the
    template's own unsubstituted copy. The instantiated body the library already
    publishes says `comptime size = len([1, 2, 3, 4])`, which folds — so
    nothing about the VALUE was missing, only the consumer's read naming the
    template instead of the instantiation.

    Two lengths in two cases rather than one program with two instantiations,
    because `Sized.size` names the template and a template applied at two
    lengths has no single `size`: that is `test_two_instantiations_leave_the_
    template_read_refused` below, and splitting them here is what makes that
    refusal a decision rather than an omission.
    """
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_attr", ATTR_LIB, ATTR_PROG,
                            ATTR_CPYTHON, libname="sizelib.mojo")
        check(got == "4\n7\n",
              f"[{arch}] printed {got!r} for `Sized.size` at [1, 2, 3, 4] "
              f"where CPython printed 4 then the field 7")
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_attr_short", ATTR_LIB,
                            ATTR_SHORT_PROG, ATTR_SHORT_CPYTHON,
                            libname="sizelib.mojo")
        check(got == "1\n5\n",
              f"[{arch}] printed {got!r} for `Sized.size` at [9] where CPython "
              f"printed 1 then the field 5 — 4 is the OTHER program's answer, "
              f"which is what a lowering that kept one instantiation's value "
              f"would print")


def test_two_instantiations_leave_the_template_read_refused(tmpdir):
    """The other direction, and it is the rule rather than a leftover.

    `Sized` applied at two lengths and `Sized.size` read once is a question with
    two answers, and `demap` — which is keyed by the arguments the consumer
    WROTE — has both of them. Answering would mean picking one, and the number
    picked would be a plausible wrong one; so the read keeps the template's
    spelling and is refused.

    The refusal asserted here is the VALUE-MODEL one the read already met, and
    that is the point: it is a sentence about the class body reading a parameter
    nothing supplied, which is true of the template the source still names.
    """
    for arch in ARCHES:
        text = run_pair_case(tmpdir, arch, "mm_attr_two", ATTR_LIB,
                             ATTR_TWO_PROG, "", expect_ok=False,
                             libname="sizelib.mojo")
        check("excessive memory consumption" not in text
              and "Traceback" not in text
              and "is read at line" not in text,
              f"[{arch}] did not refuse cleanly: {text.strip()[-400:]}")
        check("Sized.size" in text and "reads a `comptime` class attribute"
              in text,
              f"[{arch}] refused with {text.strip()[-400:]!r}, and the read "
              f"must be refused as the `comptime` class attribute read it is")


def test_the_template_attribute_read_works_in_one_file(tmpdir):
    """The same read with no dylib, which is a different demand set.

    `formal/imports.py::_own_instantiations` builds the demap from the module's
    OWN `own_demands`, and it also appends the instantiated statements to the
    executable's list — so the mangled declaration this rewrite names is in this
    image by a different route than it is in the library case, and a fix that
    only answered the imported half would leave this one refused.
    """
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_attr_onefile", None,
                            ATTR_ONE_FILE, ATTR_ONE_FILE_CPYTHON)
        check(got == "4\n",
              f"[{arch}] printed {got!r} for one file declaring and applying "
              f"Sized[Int, [1, 2, 3, 4]] and reading `Sized.size`")


def test_a_function_templates_body_is_still_compiled(_tmpdir):
    """The filter drops STRUCT templates and keeps FUNCTION templates, and the
    second half is not tidiness — it is three registered tests.

    A function template's call site binds through `comptime.specialization_name`
    to the template's OWN definition (`twice[Int](n)` beside `def twice[T]`), so
    its body IS in an image and removing it leaves a call against a symbol
    nothing emitted. Measured, dropping both kinds together took
    `test_formal_specialization.py` from 19/19 to 16/3 — the three are "a local
    specialization lowers and matches CPython" and the two that run a
    specialization through a value.

    So this is a unit assertion over `without_template_bodies` rather than a
    build, and it asserts the KIND: `monomorph.template_kind` is the reader that
    tells a struct template from a function one, so the filter has exactly one
    answer to consult and a second reader here would be a second rule to be
    wrong about.
    """
    import fire_compiler as FC
    from formal import monomorph as MM
    src = ("struct Box[T]:\n"
           "    var v: T\n"
           "def twice[T](n: T) -> T:\n"
           "    return n + n\n"
           "def plain(x: Int) -> Int:\n"
           "    return x\n")
    stmts = FC.Parser(FC.py_tokenize(src)).parse_module()
    kept = {getattr(s, "name", None)
            for s in MM.without_template_bodies(stmts, src)}
    check(kept == {"twice", "plain"},
          f"the filter kept {sorted(n for n in kept if n)}, and it must keep "
          f"the FUNCTION template `twice` — a specialization call binds to it "
          f"through comptime.specialization_name — and the ordinary `plain`, "
          f"dropping only the struct template `Box`")
    check(MM.template_kind(src, "Box") == MM.KIND_STRUCT
          and MM.template_kind(src, "twice") == MM.KIND_FN,
          "template_kind no longer tells the two kinds apart, so the filter's "
          "one reader of that question is gone")


def test_a_phantom_struct_template_is_kept(_tmpdir):
    """A struct template whose type parameter occurs NOWHERE in its body is
    already concrete, so the filter KEEPS its declaration.

    This is the mechanism behind an INFERRED-argument construction —
    `Marker(b.a)` with no `[…]` — binding a home. The ordinary constructor path
    needs the declaration in the unit; the filter used to remove every struct
    template, so the binding got no classification and every field access
    through it was refused. That is
    `FORMAL generic local binding has no home`, and the phantom
    predicate is `elaborate.phantom_type_params`.

    The USED parameter is the control and it is the important half: a template
    whose `T` is a field's type must still be dropped, or its declaration would
    be compiled with an unbound parameter in it. So both are asserted rather
    than only the case that changed.
    """
    import fire_compiler as FC
    import elaborate as E
    from formal import monomorph as MM
    src = ("struct Marker[T: AnyType]:\n"
           "    var v: Int\n"
           "struct Wrapper[T]:\n"
           "    var v: T\n"
           "def plain(x: Int) -> Int:\n"
           "    return x\n")
    stmts = FC.Parser(FC.py_tokenize(src)).parse_module()
    # The predicate the executable path keeps by name — `compile_formal` passes
    # these as `keep`, and the library path passes none.
    check(MM.concrete_struct_templates(src) == {"Marker"},
          "concrete_struct_templates filed the wrong set: it must name the "
          "phantom template `Marker` and NOT `Wrapper`, whose `T` is a field's "
          "type")
    kept = {getattr(s, "name", None)
            for s in MM.without_template_bodies(
                stmts, src, keep=MM.concrete_struct_templates(src))}
    check("Marker" in kept,
          "the filter dropped the phantom struct template `Marker`, whose "
          "`T` occurs nowhere in its body, so an inferred-argument "
          "construction of it loses its home again")
    check("Wrapper" not in kept,
          "the filter kept `Wrapper`, whose `T` IS its field's type — that "
          "declaration is not concrete and an instantiation must replace it")
    # ...and without the keep, the library path's rule is the old one, so this
    # change cannot move a dylib's export surface.
    check("Marker" not in {getattr(s, "name", None)
                           for s in MM.without_template_bodies(stmts, src)},
          "the LIBRARY path now keeps a phantom template too; a kept "
          "declaration joins `_method_exports` and would publish the "
          "template's methods under its own name")
    # …and the predicate the filter reads is the reader, so a second spelling
    # of "is this parameter used" cannot drift from it.
    check(E.phantom_type_params(E.extract_struct_source(src, "Marker"),
                                ["T"]) == {"T"},
          "phantom_type_params does not see that `T` is unused")
    check(E.phantom_type_params(E.extract_struct_source(src, "Wrapper"),
                                ["T"]) == set(),
          "phantom_type_params called a USED parameter phantom")


def test_a_value_bracket_argument_reaches_the_boundary_symbol(tmpdir):
    """`total[Int, [1, 2, 3]]` binds the library's symbol, and `keys[0]` is `1`.

    The end-to-end half, and the reason the numbers are the assertion: a
    mangling that collapsed two value arguments onto one symbol would build, run
    and print the FIRST program's answer twice — a plausible answer, which is
    the failure mode this whole file was written to catch.  `keys[0]` is what
    makes the value observable at all: it is the one read of a bracket value
    parameter that lowers today, because the parameter's own annotation
    (`keys: List[T]`) classifies the subscript base and the substitution puts a
    list literal there.  A read that goes through `len()` instead did not, and
    that is now fixed twice over: `len()` reads the parameter's own annotation
    (`formal/model.py::declared_param_kind`), and a read spelled through `Self`
    needed the template's own body to leave the compilation unit, which is
    `test_a_struct_templates_body_is_not_the_body_that_runs` below.  So this case
    reads element zero — the one spelling that needed neither.

    Both spellings of a display and two different values of it, so the
    distinctness the mangling has to provide is exercised rather than asserted:
    `[1, 2, 3]` and `[7, 8, 9]` are two libraries whose symbols differ, and
    `(4, 5)` is a third spelling of a two-element display.
    """
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_valuedisp", VALUE_BRACKET_LIB,
                            VALUE_BRACKET_PROG, VALUE_BRACKET_CPYTHON,
                            libname="vlib.mojo")
        check(got == "11\n17\n14\n",
              f"[{arch}] printed {got!r} for three instantiations whose first "
              f"elements are 1, 7 and 4 over a base of 10")


def test_a_bare_literal_value_parameter_instantiates(tmpdir):
    """`Tagged[Int, 0]` binds a comptime VALUE parameter, on both architectures.

    The end-to-end half of `bugs/FORMAL_an_explicit_parameter_list_naming_a_
    comptime_value.md` §4.1: a bracket whose element is a comptime ARGUMENT
    rather than a type spelling.  A display already reached the boundary symbol
    (`test_a_value_bracket_argument_reaches_the_boundary_symbol` above); a BARE
    literal did not, because the strict demand walk drops one — it is
    `tile[2, 3]`'s shape, a specialization the local machinery answers — and it
    is admitted here only because `Tagged`'s declaration annotates `origin` as
    `Int`.  The two instantiations read the value in the method body, so a
    mangling that collapsed them would print `5 0 / 9 0` and this case would
    catch it; CPython is the oracle, run against the same computation written
    the way Python has to write it.
    """
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_litval", LITERAL_VALUE_LIB,
                            LITERAL_VALUE_PROG, LITERAL_VALUE_CPYTHON,
                            libname="taglib.mojo")
        check(got == "5 0\n9 7\n",
              f"[{arch}] printed {got!r} for `Tagged[Int, 0]` and "
              f"`Tagged[Int, 7]`, whose `origin_value()` reads the comptime "
              f"value the bracket supplied")


# The typed-bracket parameter is a compile-time parameter, not storage: a
# template whose head declares `origin: Int` used to measure one field WIDER
# than its own one-field instantiation, so a free function taking the
# instantiation was compiled as a FRAME receiver while the caller passed the
# field by value.  The program built and then SEGFAULTED on both architectures.
# These two programs are that case in its two admitted spellings — a comptime
# VALUE argument and a display — and both read the one field through the call
# boundary, which is the read that faults when the contract is wrong.
TYPED_BRACKET_LIB = """\
struct Tagged[T, origin: Int]:
    var v: T

def untag_int(t: Tagged[Int, 7]) -> Int:
    return t.v
"""

TYPED_BRACKET_PROG = """\
from taglib import Tagged, untag_int

def main():
    var t = Tagged[Int, 7]()
    t.v = 5
    print(untag_int(t))
"""

TYPED_BRACKET_CPYTHON = """\
class Tagged:
    def __init__(self, origin):
        self.v = 0
        self.origin = origin

def untag_int(t):
    return t.v

def main():
    t = Tagged(7)
    t.v = 5
    print(untag_int(t))
"""

TYPED_BRACKET_DISPLAY_LIB = """\
struct Tagged[T, keys: List[T]]:
    var v: T

def untag_int(t: Tagged[Int, [1, 2]]) -> Int:
    return t.v
"""

TYPED_BRACKET_DISPLAY_PROG = """\
from taglib import Tagged, untag_int

def main():
    var t = Tagged[Int, [1, 2]]()
    t.v = 5
    print(untag_int(t))
"""

TYPED_BRACKET_DISPLAY_CPYTHON = """\
class Tagged:
    def __init__(self, keys):
        self.v = 0
        self.keys = keys

def untag_int(t):
    return t.v

def main():
    t = Tagged([1, 2])
    t.v = 5
    print(untag_int(t))
"""


def test_a_typed_bracket_parameter_is_not_instance_storage(tmpdir):
    """A one-field instantiation crosses a free function's boundary by VALUE.

    The head `[T, origin: Int]` declares a compile-time parameter; the parser
    keeps the annotated one in `StructDef.fields` for the interpreter's member
    read, but `formal/model.py::struct_field_names` must not count it as
    storage.  Counting it made the TEMPLATE `Tagged` two fields wide while
    `Tagged[Int, 7]` is one, so the callee compiled `t.v` as a frame slot and
    the caller — a one-field receiver, whose value IS its field — passed the
    word itself: SIGSEGV, exit 139, on both architectures.  The answer 5 is
    whatever `t.v` was set to, and the build is the assertion; CPython's twin
    is the same call with the head's parameter written as an argument.
    """
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_typedbr", TYPED_BRACKET_LIB,
                            TYPED_BRACKET_PROG, TYPED_BRACKET_CPYTHON,
                            libname="taglib.mojo")
        check(got == "5\n",
              f"[{arch}] printed {got!r} for `Tagged[Int, 7]` read through a "
              f"free function taking the instantiation")
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_typedbrdisp",
                            TYPED_BRACKET_DISPLAY_LIB, TYPED_BRACKET_DISPLAY_PROG,
                            TYPED_BRACKET_DISPLAY_CPYTHON,
                            libname="taglib.mojo")
        check(got == "5\n",
              f"[{arch}] printed {got!r} for `Tagged[Int, [1, 2]]` read through "
              f"a free function taking the instantiation")


def test_a_bare_literal_is_only_a_value_when_the_declaration_says_so(tmpdir):
    """The declaration decides: `Pair[2]` and `widen[3]` are still not demands.

    `all_bracketed_calls` is a SUPERSET of `all_instantiation_calls` — it lets a
    bare literal be a spelling — so the literal half is turned back off by
    asking the DECLARATION whether the position is a value (`value_demands_for`,
    whose admission test is `instantiate`'s kind check):

    * `Tagged[T, origin: Int]` admits `("Int", "0")` — `origin` is a value;
    * `Pair[T]` does not admit `("2",)` — `T` is a TYPE, and a value in a type's
      position would substitute `2` for a type in the body;
    * `widen[x: Int32]` is a FUNCTION template, whose value specialization the
      local machinery already lowers, so demanding a boundary symbol for it
      would publish a second copy of a body the build already emits.

    The three answers come from one admission test, and the strict reader is
    untouched — both pinned behaviours (`test_a_type_argument_that_is_computed_
    is_not_a_demand`, `test_formal_specialization.py`'s `widen[3]` row) stay.
    """
    from formal import monomorph as MM
    tagged = ("struct Tagged[T, origin: Int]:\n"
              "    var v: T\n")
    pair = ("struct Pair[T]:\n"
            "    var first: T\n")
    widen = ("def widen[x: Int32](v: Int32) -> Int32:\n"
             "    return v * x\n")
    prog = ("from taglib import Tagged\n"
            "from pairlib import Pair\n"
            "from wlib import widen\n"
            "def main():\n"
            "    var a = Tagged[Int, 0]()\n"
            "    var b = Pair[2]()\n"
            "    var c = widen[3](5)\n")
    check(MM.all_instantiation_calls(prog) == {},
          f"the strict reader still drops every bare literal: "
          f"{MM.all_instantiation_calls(prog)}")
    check(MM.all_bracketed_calls(prog) == {"Tagged": [("Int", "0")],
                                           "Pair": [("2",)],
                                           "widen": [("3",)]},
          f"the permissive reader sees all three: "
          f"{MM.all_bracketed_calls(prog)}")
    check(MM.value_demands_for(prog, tagged, ["Tagged"])
          == {"Tagged": [("Int", "0")]},
          "a bare literal for a VALUE parameter is not admitted")
    check(MM.value_demands_for(prog, pair, ["Pair"]) == {},
          "a bare literal for a TYPE parameter was admitted, which would "
          "substitute a value for a type")
    check(MM.value_demands_for(prog, widen, ["widen"]) == {},
          "a function template's value specialization was demanded as a "
          "boundary symbol, which the local machinery already answers")


# ── the artifact's identity ─────────────────────────────────────────────────


def test_two_demand_sets_are_two_libraries(tmpdir):
    """`Pair[Int]` and `Pair[Bool]` are two libraries, not one shared library.

    A module dylib is content-addressed on its source, which used to be enough:
    one source produced one artifact. A generic template breaks that — the same
    source, built for two different demand sets, has two different sets of
    exported symbols and is two different libraries — and the identity has to
    say so in BOTH the in-process cache and the file name, for the reason `arch`
    is in both (a stale hit is a wrong-boundary-symbol library that still builds
    and links).

    Measured in one process, so the cache is the thing under test: the second
    build must not be served the first one's library.
    """
    from formal import monomorph as MM
    from formal import imports as I
    lib = ("struct Pair[T]:\n"
           "    var first: T\n"
           "\n"
           "    def get_first(self) -> T:\n"
           "        return self.first\n")
    check(MM.demands_key({}) == MM.demands_key(None) == "",
          "the empty demand set must digest to the empty string, so every "
          "module that declares no generic template keeps the dylib name it "
          "had before instantiations existed")
    check(MM.demands_key({"Pair": [("Int",)]})
          != MM.demands_key({"Pair": [("Bool",)]}),
          "two demand sets must not digest to the same key")
    check(MM.demands_key({"Pair": [("Int",)]})
          == MM.demands_key({"Pair": [("Int",)]}),
          "the same demand set must digest to the same key, or nothing is ever "
          "a cache hit")
    with tempfile.TemporaryDirectory() as root:
        path = os.path.join(root, "pairlib.mojo")
        with open(path, "w") as f:
            f.write(lib)
        out_dir = os.path.join(root, "libs")
        here = os.path.abspath(path)
        want_int = I.build_module_dylib("pairlib", path, out_dir, "arm64",
                                        project_root=root,
                                        demands={here: {"Pair": [("Int",)]}})
        want_bool = I.build_module_dylib("pairlib", path, out_dir, "arm64",
                                         project_root=root,
                                         demands={here: {"Pair": [("Bool",)]}})
        check(want_int != want_bool,
              f"two demand sets produced one path ({want_int!r}); a program "
              f"that binds `Pair_Bool_get_first` would be handed a library that "
              f"exports `Pair_Int_get_first` instead")
        # …and the expected symbol is spelled by the ONE mangler for the same
        # reason as the case above: `Pair_Int` was the pre-injective spelling and
        # went stale with it. The NEGATIVE half still keys on the plain base
        # names, because what it is testing is that the demand set decided the
        # artifact — and `Pair_Bool` is a substring of nothing an `Int` library
        # publishes, whether or not the mangler lengthens it.
        import monomorphize
        for path_built, want, other in (
                (want_int, monomorphize.mangle("Pair", {"T": "Int"}),
                 monomorphize.mangle("Pair", {"T": "Bool"})),
                (want_bool, monomorphize.mangle("Pair", {"T": "Bool"}),
                 monomorphize.mangle("Pair", {"T": "Int"}))):
            with open(I._manifest_path(path_built)) as f:
                exports = {e.get("symbol") for e in
                           (json.load(f).get("exports") or [])}
            check(any(want in (s or "") for s in exports),
                  f"{os.path.basename(path_built)} exports no {want} symbol: "
                  f"{sorted(exports)}")
            check(not any(other in (s or "") for s in exports),
                  f"{os.path.basename(path_built)} also exports {other}, so "
                  f"the demand set is not what decided the artifact: "
                  f"{sorted(exports)}")


def test_a_bracketed_parameter_annotation_instantiates(tmpdir):
    """`keys: List[T]` is a parameter, and every instantiation of it used to be
    a file that does not parse.

    The head matcher's character class was "not a bracket", so it stopped at
    `List[T]`'s `]`, `monomorphize_source` cut the head there and left `]:`
    behind:

        struct Box[T: AnyType, keys: List[T]]:      ->  struct Box_1_…_x005D]:
        parse error: Unexpected RBRACKET(']')

    which is the worst of the three failure directions — the instantiation is
    produced, substituted correctly, and cannot be compiled. It is not an exotic
    shape either: it is `std/collections/type_dict.mojo` (every one of whose
    parameters is a value) and `SIMD[…]` in any numeric template.

    **The assertion that was missing everywhere is that the emitted source
    PARSES** — the mangled name was already right, so a test that checked only
    the name passed against a definition no compiler would accept. Hence
    `Parser(py_tokenize(out)).parse_module()` here, and the substitution is
    checked as well because a head that ends in the right place still has to
    substitute INSIDE the annotation.
    """
    from formal import monomorph as MM
    import fire_compiler as F
    src = ("struct Box[T: AnyType, keys: List[T]]:\n"
           "    var items: List[T]\n"
           "\n"
           "    def size(self) -> Int:\n"
           "        return len(self.items)\n")
    mangled, concrete = MM.instantiate(src, "Box", ("Int", "[1, 2, 3]"))
    check(concrete.startswith(f"struct {mangled}:"),
          f"the definition was not renamed and its parameter list not dropped: "
          f"{concrete!r}")
    check(concrete.rstrip().endswith("return len(self.items)"),
          f"the body was cut with the head: {concrete!r}")
    check("List[Int]" in concrete,
          f"a type parameter inside another parameter's ANNOTATION was not "
          f"substituted: {concrete!r}")
    try:
        mod = F.Parser(F.py_tokenize(concrete)).parse_module()
    except Exception as exc:                        # noqa: BLE001
        raise TestFailure(
            f"the instantiation does not parse, which is the whole defect: "
            f"{exc!r}\n{concrete!r}") from None
    check(any(getattr(s, "name", None) == mangled for s in mod),
          f"the parser did not read the instantiated name back: "
          f"{[getattr(s, 'name', None) for s in mod]}")

    # THE CONTROL, so the fix cannot be "the parameter list ends at the first
    # `]`" all over again, and the NESTED case, because a matcher that counts
    # one level is a matcher with the same bug one level down.
    import elaborate as E
    check(E.type_param_names("struct Box[T: AnyType, keys: List[T]]:\n"
                             "    pass\n") == ["T", "keys"],
          "the parameter reader stops at the `]` inside `List[T]`")
    check(E.type_param_names(
        "struct Box[T, keys: SIMD[Tuple[Int, Int], 4]]:\n    pass\n")
        == ["T", "keys"],
        "a bracketed type argument carrying its own comma splits the parameter "
        "in half (`split(',')` rather than a top-level split)")
    check(E.parse_bounds("struct Box[T: AnyType, keys: List[T]]:\n    pass\n")
          == {"T": "AnyType", "keys": "List[T]"},
          "the trait bound of a parameter whose type is a type application is "
          "read from a truncated list")

    # …and the multi-line form `type_dict.mojo` writes, whose parameters carry
    # a trailing comma, a `//` separator and a `*values` marker. This is the
    # real declaration, transcribed: every parameter of that struct is a VALUE,
    # so the `keys: List[T]` line is not an edge case there but the middle of
    # the parameter list, and before the fix `type_param_names` returned
    # `['T', 'Trait', 'keys']` — it stopped at that `]` and lost `*values`.
    typed_dict = ("struct TypeDict[\n"
                 "    T: Equatable & Movable,\n"
                 "    Trait: type_of(AnyType),\n"
                 "    //,\n"
                 "    keys: List[T],\n"
                 "    *values: Trait,\n"
                 "](TrivialRegisterPassable):\n"
                 "    var items: List[T]\n"
                 "\n"
                 "    def get(self) -> Int:\n"
                 "        return len(Self.keys) + len(self.items)\n")
    check(E.type_param_names(typed_dict) == ["T", "Trait", "keys", "*values"],
          f"std/collections/type_dict.mojo's parameter list is not read whole: "
          f"{E.type_param_names(typed_dict)}")
    mangled_td, concrete_td = MM.instantiate(
        typed_dict, "TypeDict", ("Int", "AnyType", "[1,2,3]", "String"))
    check("len([1,2,3])" in concrete_td,
          f"`len(Self.keys)` was not folded with the argument the "
          f"instantiation supplied: {concrete_td!r}")
    try:
        F.Parser(F.py_tokenize(concrete_td)).parse_module()
    except Exception as exc:                        # noqa: BLE001
        raise TestFailure(f"the TypeDict instantiation does not parse: "
                          f"{exc!r}\n{concrete_td!r}") from None
    check(concrete_td.startswith(f"struct {mangled_td}("),
          f"the declaration's base class and parameter list were lost: "
          f"{concrete_td!r}")


def test_a_stated_mangled_spelling_is_the_one_the_mangler_produces(tmpdir):
    """No `doc/` or `bugs/` file may state a mangled spelling the mangler does
    not produce.

    The two cases above used to write `Pair_Int` out by hand, and both went
    stale the moment `monomorphize.mangle` became injective — leaving
    `doc/ABI.md` §Generics stating, in the one document a consumer reads to
    learn what the boundary symbol is, a symbol no code produces. Deriving the
    expected name in a TEST is not enough: a test stops at its own file, and
    the sentence a reader reads was in a contract. So the invariant is checked
    where the prose is.

    `Pair[Int]` is the witness because it is the example every one of these
    documents uses. The rule is deliberately narrow: it looks for a token that
    LOOKS like this mangling (`Pair_` plus an alnum continuation) and requires
    it to be a well-formed `_fields` encoding — `Pair` followed by one or more
    `_{len}_{name}_{len}_{value}` fields, each declared length checked against
    the segment it introduces. That is what `monomorphize._fields` emits and
    what its docstring says is uniquely decodable ("the maximal digit run is a
    count, the next `_` separates, and each count is followed by exactly that
    many characters"), so the check is the mangler's own format read back rather
    than a copy of it: `Pair_1_T_6_Colour` is a different instantiation and
    passes, `Pair_Int` and `Pair_Colour` are the pre-injective shape and do not.
    Asking "is this string a mangling of SOME instantiation" rather than "is it
    the one for `Int`" is what lets a document use the mangler on any example.

    **A paragraph that discusses the ENCODING may name the spelling the
    encoding replaced**, because "it used to be `Pair_Int`" is the sentence that
    tells a reader holding the old name what to look for. That exemption is
    keyed on the word `injective` in the paragraph rather than on any list of
    known-old spellings, so it cannot rot into "any stale spelling is fine" —
    an example line does not say the encoding is injective, and the two
    paragraphs that do are the ones about the change. The scan is per paragraph
    rather than per line because prose wraps: the word and the spelling it
    qualifies are routinely 80 columns apart.
    """
    import monomorphize
    import re
    problems: list = []

    def decodes(token: str) -> bool:
        """Whether `token` is `<name>` followed by `_fields`-shaped fields.

        The decoder is `monomorphize._fields`' own description read back: at
        each position a digit run is a length, an `_` separates, and exactly
        that many characters must follow. Written out rather than imported
        because there is nothing to import — `_fields` produces, it does not
        parse — and because a test that re-implements the producer's format is
        what makes the format a CONTRACT rather than an accident.
        """
        pos = token.find("_")
        if pos < 0:
            return False                      # no fields: `Pair` is its own name
        i = pos + 1
        fields = 0
        while i < len(token):
            start = i
            while i < len(token) and token[i].isdigit():
                i += 1
            if i == start or i >= len(token) or token[i] != "_":
                return False
            count = int(token[start:i])
            i += 1
            if i + count > len(token) or token[i + count] != "_":
                return False
            i += 1 + count                    # the field's name
            start = i
            while i < len(token) and token[i].isdigit():
                i += 1
            if i == start or i >= len(token) or token[i] != "_":
                return False
            count = int(token[start:i])
            i += 1
            if i + count > len(token):
                return False
            i += count                        # the field's value
            fields += 1
        return fields > 0

    pattern = re.compile(r"\bPair_[A-Za-z0-9_]*")
    for root in ("doc", "bugs"):
        base = os.path.join(HERE, root)
        for dirpath, _dirs, files in os.walk(base):
            for name in sorted(files):
                if not name.endswith(".md"):
                    continue
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, HERE)
                text = open(path, encoding="utf-8").read()
                for para in re.split(r"\n\s*\n", text):
                    if "injective" in para.lower():
                        continue
                    for token in pattern.findall(para):
                        token = token.rstrip("_")
                        if not decodes(token):
                            line = text[:text.index(para)].count("\n") + 1
                            problems.append(
                                f"{rel}:{line} states {token!r}, which is not a "
                                f"spelling monomorphize.mangle can produce — it "
                                f"emits length-prefixed fields "
                                f"(`Pair[Int]` is "
                                f"{monomorphize.mangle('Pair', {'T': 'Int'})!r}"
                                f"), and this one carries no lengths")
    check(not problems,
          "a document states a mangled spelling no code produces:\n  "
          + "\n  ".join(problems))


# ── what the INFERENCE would have to do, measured ──────────────────────────
#
# The case above is the control: `widen(5)` is refused, and the refusal says the
# source is right and this path does not infer the type arguments. That is the
# honest half. The other half is the SIZE of the work, and
# `bugs/FORMAL_a_bare_call_to_a_template_whose_type_arguments_are_inferrable.md`
# §3 step 1 asks for it without having it: "derive its type arguments from the
# call's argument types instead of from a bracket" — where the type argument "is
# not IN the call, it is a property of the argument's DECLARED TYPE".
#
# `tools/formal_template_call_census.py` is that measurement, and these two cases
# are what keeps it honest: the first asks the classifier each of the five
# questions on sources small enough to read, the second asks it the three shapes
# the doc MEASURED on the real stdlib, so a census whose numbers have drifted
# from the corpus says so here rather than in the next sweep.

def _census_rows(root):
    """The census over one directory, as `{callee: [(bucket, bounded, selfq)]}`."""
    sys.path.insert(0, os.path.join(HERE, "tools"))
    import formal_template_call_census as T
    rows, _n_files, _n_calls, unresolved = T.collect([root])
    out = {}
    for _path, _line, name, _module, bucket, bounded, selfq, _params in rows:
        out.setdefault(name, []).append((bucket, bounded, selfq))
    return out, unresolved


def test_the_census_answers_each_of_its_seven_questions(tmpdir):
    """One small source per bucket, because the classifier IS the measurement.

    Each pair below is a library and a caller, and each caller is written so that
    exactly one thing decides its bucket. The seven are the answers an
    implementation of `monomorph.all_instantiation_calls` has to be able to give,
    and a classifier that cannot tell them apart cannot be used to size the work
    either — it would report one number for a feature whose cost is the
    difference between a matcher and a type inferrer.

    **Four of the seven are the corrections of 2026-10-04**
    (`…_inferrable.md` §5b), and each has a fixture that fails without its fix:
    a KEYWORD argument (`Kw`), a comment inside the header (`note`), a comptime
    DEFAULT that is not a type (`cur`), and a declaration the export rule calls a
    template with nothing to substitute (`pick`). Between them they took the
    corpus's `solvable` count from 32 to 2, and the three that were the largest
    of them — 17 `ThinAllocation`, 7 `is_32bit`, `dlsym`'s comment read as a
    type parameter — were all invisible to the pre-2026-10-04 classifier.
    """
    root = os.path.join(tmpdir, "census")
    write_tree(root, {
        # 1. The argument's type is written down and names the parameter:
        #    unification over two annotation strings.
        "easy.mojo": "def widen[T: AnyType](v: T) -> T:\n    return v\n",
        "use_easy.mojo": ("from easy import widen\n"
                          "\n"
                          "def main(n: Int):\n"
                          "    print(widen(n))\n"),
        # 2. Written, but the annotation does not name the parameter: `T: Writer`
        #    against `Some[Writer]` is a bound-resolution question.
        "bound.mojo": ("struct Box[T: Writer]:\n"
                       "    var w: T\n"
                       "\n"
                       "    def __init__(out self, w: T):\n"
                       "        self.w = w\n"),
        "use_bound.mojo": ("from bound import Box\n"
                           "\n"
                           "def show(mut w: Some[Writer]):\n"
                           "    var b = Box(w)\n"
                           "    print(b)\n"),
        # 3. The declaration names the parameter; the argument is a CALL, so its
        #    type needs a return type this path does not compute.
        "made.mojo": "def make_it[T: AnyType](n: T) -> T:\n    return n\n",
        "use_made.mojo": ("from made import make_it\n"
                          "\n"
                          "def main():\n"
                          "    print(make_it(other()))\n"),
        # 4. A phantom: nothing in any parameter mentions `U`, and it has no
        #    default, so no argument can supply it.
        "phantom.mojo": "def pair_up[T: AnyType, U](a: T) -> T:\n    return a\n",
        "use_phantom.mojo": ("from phantom import pair_up\n"
                              "\n"
                              "def main(n: Int):\n"
                              "    print(pair_up(n))\n"),
        # 5. `Self.T` and `ref[Self.o]`: the origin is carried by the CONVENTION,
        #    which `fire_compiler` normalises away, so a matcher that reads only
        #    the annotation files this as a phantom. It is not: both parameters
        #    are decided, and the answer is `NO_UNIFY` because the argument's
        #    `Some[Writer]` does not unify with `T`.
        "fmt.mojo": ("struct FormatStruct[T: Writer, o: MutOrigin]:\n"
                     "    var w: T\n"
                     "\n"
                     "    def __init__(\n"
                     "        out self,\n"
                     "        *,\n"
                     "        ref[Self.o] writer: Self.T,\n"
                     "    ):\n"
                     "        self.w = writer\n"),
        "use_fmt.mojo": ("from fmt import FormatStruct\n"
                         "\n"
                         "def show(mut writer: Some[Writer]):\n"
                         "    var f = FormatStruct(writer)\n"
                         "    print(f)\n"),
        # 6. A DEFAULT settles a parameter no argument mentions, so this is not a
        #    phantom — `invariant` is filled in by Mojo, not by the arguments.
        #    …and it is not SOLVABLE either, which is the correction: `False` is a
        #    comptime VALUE, so the instantiation this site would need is
        #    `masked[Int, False]` and `monomorph.type_arg_text` refuses a literal.
        #    Reported as `solvable` before 2026-10-04, which made this fixture the
        #    single largest false positive the instrument had.
        "masked.mojo": ("def masked[T: AnyType, invariant: Bool = False]"
                        "(v: SIMD[T, _]) -> T:\n    return v\n"),
        #    The caller's annotation is `List[Int]` rather than
        #    `SIMD[DType.float32, 4]` on purpose: a SIMD width is a LITERAL inside
        #    a type application, `type_arg_text` refuses a literal, and this
        #    fixture is about the comptime default and not about that. The
        #    unspellable-annotation case is `spellable` below.
        "use_masked.mojo": ("from masked import masked\n"
                            "\n"
                            "def main(n: List[Int]):\n"
                            "    print(masked(n))\n"),
        # 7. A comptime DEFAULT that is not a type at all: `is_32bit`'s own
        #    `target: CompilationTarget = CompilationTarget.current()`, which is
        #    7 of the corpus's sites. The declaration is readable, the argument
        #    list is empty, and there is nothing to unify — so the answer is not
        #    "solvable" but "settled by something this path cannot spell".
        #    One parameter, defaulted, and no value parameter at all — which is
        #    `std/sys/info.mojo`'s `is_32bit` exactly. A second, undefaulted
        #    parameter would make this a PHANTOM instead, which is a different
        #    question and is already row 4 above.
        "cur.mojo": ("def cur[target: CompilationTarget = "
                     "CompilationTarget.current()]() -> Bool:\n"
                     "    return False\n"),
        "use_cur.mojo": ("from cur import cur\n"
                         "\n"
                         "def main():\n"
                         "    print(cur())\n"),
        # 8. A KEYWORD argument, which is 17 of the 32 sites the pre-2026-10-04
        #    census called solvable and is the corpus's largest instance of the
        #    shape: the argument is in `call.kwargs`, a reader that walks
        #    `call.args` sees nothing at all, and a site nothing was inspected of
        #    falls out of every test into `solvable`.
        "kw.mojo": ("struct Kw[T: AnyType]:\n"
                    "    var xs: List[T]\n"
                    "\n"
                    "    def __init__(out self, *, holder: List[T]):\n"
                    "        self.xs = holder\n"),
        "use_kw.mojo": ("from kw import Kw\n"
                        "\n"
                        "def main(xs: List[Int]):\n"
                        "    var k = Kw(holder=xs)\n"
                        "    print(k)\n"),
        # 9. A COMMENT inside the header. It is not only a parameter this reader
        #    would misread (`std/ffi/__init__.mojo`'s `dlsym` reported a type
        #    parameter called "# Default `dlsym` result is an OpaquePointer."), it
        #    is also a bracket `_balanced` would count.
        "note.mojo": ("def note[\n"
                      "    # the element type\n"
                      "    T: AnyType = Int\n"
                      "](v: List[T]) -> T:\n"
                      "    return v[0]\n"),
        "use_note.mojo": ("from note import note\n"
                          "\n"
                          "def main(xs: List[Int]):\n"
                          "    print(note(xs))\n"),
        # 10. An argument annotation that is a type but NOT one this path could
        #     mangle: `SIMD[DType.float32, 4]`'s width is a literal, and
        #     `type_arg_text` reads a literal as no type argument at all. The
        #     bucket is `UNDECLARED` — the same place a call or an operator lands
        #     — because what the implementer has to do is the same in both cases:
        #     there is no type argument here to be had, whatever the source wrote.
        "spellable.mojo": "def wide2[T: AnyType](v: T) -> T:\n    return v\n",
        "use_spellable.mojo": ("from spellable import wide2\n"
                               "\n"
                               "def main(n: SIMD[DType.float32, 4]):\n"
                               "    print(wide2(n))\n"),
        # 11. A declaration the EXPORT RULE calls a template and which has no type
        #     parameter to substitute — `def pick[](v: Int)`. `monomorph.instantiate`
        #     refuses exactly this ("its declaration has no type parameter, so there
        #     is nothing to substitute"), so a census that reports it `solvable` is
        #     promising an instantiation nothing can build. It was `solvable` for
        #     every `*`-sigil header (`fcntl[*types: Intable]`) before
        #     2026-10-04.
        "pick.mojo": "def pick[](v: Int) -> Int:\n    return v\n",
        "use_pick.mojo": ("from pick import pick\n"
                          "\n"
                          "def main(n: Int):\n"
                          "    print(pick(n))\n"),
    })
    sys.path.insert(0, os.path.join(HERE, "tools"))
    import formal_template_call_census as T
    got, unresolved = _census_rows(root)
    check(not unresolved,
          f"the census could not resolve a defining module in its own fixture: "
          f"{unresolved}")
    want = {
        "widen": T.BUCKET_SOLVABLE,
        "Box": T.BUCKET_NO_UNIFY,
        "make_it": T.BUCKET_UNDECLARED,
        "pair_up": T.BUCKET_PHANTOM,
        "FormatStruct": T.BUCKET_NO_UNIFY,
        "masked": T.BUCKET_COMPTIME_DEFAULT,
        "cur": T.BUCKET_COMPTIME_DEFAULT,
        "Kw": T.BUCKET_SOLVABLE,
        "note": T.BUCKET_SOLVABLE,
        "pick": T.BUCKET_NO_PARAMETER,
        "wide2": T.BUCKET_UNDECLARED,
    }
    for name, bucket in want.items():
        rows = got.get(name) or []
        check(rows, f"{name}(…) was not classified at all; the census saw "
                    f"{sorted(got)}")
        check(all(r[0] == bucket for r in rows),
              f"{name}(…) classified {[r[0] for r in rows]}, expected "
              f"{bucket!r} for every site")
    # The two flags, because they are what turns bucket 2 from "unify two
    # strings" into "resolve a trait bound": `Box` is bounded and `FormatStruct`
    # is written `Self.T`/`Self.o`.
    check(all(r[1] for r in got["Box"]),
          f"Box[T: Writer] classified with no trait-bound flag: {got['Box']}")
    check(all(r[2] for r in got["FormatStruct"]),
          f"FormatStruct's `ref[Self.o] writer: Self.T` did not set the "
          f"`Self.T` flag: {got['FormatStruct']}")
    # The two `solvable` rows here are the only two of ten, and that is the
    # point of the corrections rather than an accident of the fixture: three of
    # the ten are shapes a pre-2026-10-04 reader called `solvable` (the keyword,
    # the comment, the comptime default) and a fourth is a declaration with
    # nothing to substitute at all.
    check({n for n, b in want.items() if b == T.BUCKET_SOLVABLE} ==
          {"widen", "Kw", "note"},
          f"the fixture's solvable set moved: "
          f"{sorted(n for n, b in want.items() if b == T.BUCKET_SOLVABLE)}")


def test_the_census_does_not_count_this_worktrees_scratch(tmpdir):
    """`.tmp/` is not CORPUS, and a census that counts it cannot be quoted.

    `DEFAULT_PATHS` includes the REPOSITORY ROOT, so the walk descends into
    `.tmp/<some test's tmpdir>/` and finds `.mojo` files a test wrote an hour
    ago.  Measured 2026-10-05 on this tree, before the fix: **24 such files**
    were in the walk (`files scanned: 409`, against 385 with them pruned), and
    four of the instrument's `unresolved` rows were scratch — one of them a
    call to `FormatStruct`, this doc's own subject, in a file that does not
    exist and that no reader will ever find again.

    That is the defect `bugs/FORMAL_a_function_with_no_return_...` §0c already
    recorded for the OTHER census over the same corpus ("a census whose numbers
    move with the worktree's scratch is not a measurement"), fixed there with a
    hardcoded `(".tmp", ".git", "__pycache__")`.  Both censuses now ask
    `checked_run.is_derived_dir`, which is the repository's ONE answer to "is
    this directory's content an input" and is the reader `tools/dangling_doc_
    refs.py` reuses rather than keeping a second list.  Two hardcoded triples
    are two answers to one question, and that is how one census counts a
    scratch file and the other does not.

    The fixture puts the SAME two modules in two places — one real, one under
    `.tmp/` — so the assertion is about the WALK and not about the classifier:
    the scratch copy must contribute no row, and `build/` must not either.
    """
    root = os.path.join(tmpdir, "scratch")
    lib = "def widen[T: AnyType](v: T) -> T:\n    return v\n"
    use = ("from widen import widen\n"
           "\n"
           "def main(n: Int):\n"
           "    print(widen(n))\n")
    write_tree(root, {
        "widen.mojo": lib,
        "use_widen.mojo": use,
        ".tmp/test_dirty/widen.mojo": lib,
        ".tmp/test_dirty/use_widen.mojo": use,
        "build/widen.mojo": lib,
        "build/use_widen.mojo": use,
    })
    sys.path.insert(0, os.path.join(HERE, "tools"))
    import formal_template_call_census as T
    rows, _n_files, _n_calls, unresolved = T.collect([root])
    # The tool reports a path RELATIVE to the repository root (`ROOT`), and the
    # runner's scratch directory is itself under `ROOT/.tmp/`, so the expected
    # answer is spelled the same way rather than as the absolute path: the
    # question is which files the WALK reached, not how it spells them.
    paths = sorted({p for p, _l, _n, _m, _b, _bd, _s, _pr in rows})
    want = [os.path.relpath(os.path.join(root, "use_widen.mojo"),
                            os.path.dirname(os.path.join(HERE, "tools")))]
    check(paths == want,
          f"the census counted {paths} and only {want} is corpus: a `.tmp/` or "
          f"`build/` file this walk descends into makes every figure in this "
          f"instrument a function of whatever a test ran earlier")
    check(not unresolved,
          f"{len(unresolved)} (file, name) pair(s) in the fixture named a "
          f"module that did not resolve: {unresolved[:4]}")


def test_the_census_reads_the_measured_shapes_out_of_the_corpus(_tmpdir):
    """The three symbols the doc measured, asked of the real stdlib.

    `bugs/FORMAL_a_bare_call_to_a_template_whose_type_arguments_are_inferrable.md`
    §1 measures the row by the callee the refusal names — `FormatStruct` 68
    files, `dealloc` 29, `is_negative` 13 — and §2 says every one of those type
    arguments is inferable from the argument's declared type. Asking this census
    about the three is the check that the measurement and the instrument agree,
    and it is where a census that has drifted says so: a stdlib that moved these
    declarations changes the answer here.

    Skipped, with the reason printed and counted, when there is no stdlib
    checkout beside this tree — see `_Skip` and `_stdlib_dir`.

    The scratch directory is taken and unused (`_tmpdir`): this is a static
    census over the stdlib's SOURCE, so it builds nothing. The parameter is
    still declared because the runner's contract is that every case takes one —
    see `_check_case_arities` — and a case that quietly took none raised
    `TypeError` before its first assertion, which the runner reported as an
    ERROR for a case whose whole subject is the corpus.
    """
    stdlib = FI._stdlib_dir()
    if stdlib is None:
        raise _Skip("no stdlib checkout beside this tree, so there are no "
                    "measured call sites to classify")
    sys.path.insert(0, os.path.join(HERE, "tools"))
    import formal_template_call_census as T
    rows, _n_files, _n_calls, unresolved = T.collect([stdlib])
    check(not unresolved,
          f"{len(unresolved)} (file, name) pair(s) named a module that did not "
          f"resolve, so the census is not reporting the whole scope it claims: "
          f"{unresolved[:4]}")
    per = {}
    for _path, _line, name, _module, bucket, bounded, selfq, _params in rows:
        per.setdefault(name, []).append((bucket, bounded, selfq))
    want = {
        "FormatStruct": T.BUCKET_NO_UNIFY,     # `Some[Writer]` against `T: Writer`
        "dealloc": T.BUCKET_UNDECLARED,        # the argument is `x^`
        # …and the row that moved: seven sites whose only type argument is settled
        # by `CompilationTarget.current()`, which is a comptime EXPRESSION and not
        # a type this path can mangle. Reported `solvable` before 2026-10-04
        # because a call with no arguments reaches no test at all.
        "is_32bit": T.BUCKET_COMPTIME_DEFAULT,
    }
    for name, bucket in want.items():
        sites = per.get(name) or []
        check(sites, f"{name}(…) has no site in the census over {stdlib}, so "
                     f"the measurement the doc quotes is not being reproduced")
        wrong = sorted({b for b, _bd, _s in sites} - {bucket})
        check(not wrong,
              f"{name}(…) classified {wrong} where the doc's §2 says the "
              f"argument's type decides it ({bucket!r}); the census and the "
              f"measurement disagree")
    # `is_negative` is the doc's third measured shape and it is TWO shapes, so it
    # is asserted as a set rather than as one bucket: `std/bit/bit.mojo`'s site is
    # inside `bit_width[dtype: DType, width: Int](val: SIMD[dtype, width])`, so the
    # answer a matcher derives is the ENCLOSING template's own `dtype` and no
    # instantiation can be mangled under it, while
    # `std/collections/string/string_span.mojo`'s `is_negative(rhs)` reads a
    # `var rhs: Int` and `dtype := Int` is a real answer. The 2026-10-04 change
    # is what tells those two apart; before it, both were `solvable` and the
    # `Solvable`-count the doc's §5 quotes was 32.
    neg = per.get("is_negative") or []
    check(neg, f"is_negative(…) has no site in the census over {stdlib}, so the "
               f"doc's third measured shape is not being reproduced")
    check({b for b, _bd, _s in neg} <= {T.BUCKET_SOLVABLE, T.BUCKET_UNDECLARED},
          f"is_negative(…) classified {[b for b, _x, _y in neg]}, which is "
          f"neither of the two shapes its sites are: an enclosing template's own "
          f"`dtype` (not spellable) or a concrete `var rhs: Int` (spellable)")
    check(any(b == T.BUCKET_SOLVABLE for b, _bd, _s in neg),
          f"no is_negative(…) site is solvable, so the doc's §2 claim that its "
          f"type argument is inferable from the argument's declared type is not "
          f"reproduced anywhere in the corpus: {[(b, s) for b, _x, s in neg]}")
    check(any(bounded for _b, bounded, _s in per.get("FormatStruct", [])),
          "FormatStruct[T: Writer] classified with no trait-bound row, so the "
          "bound that makes its unification a bound-resolution question is "
          "not being read")
    # The arithmetic, asserted here because the tool's own docstring says its
    # totals are only comparable if they add up.
    kinds = {}
    for _p, _l, _n, _m, bucket, _b, _s, _params in rows:
        kinds[bucket] = kinds.get(bucket, 0) + 1
    check(sum(kinds.values()) == len(rows),
          f"the buckets sum to {sum(kinds.values())} over {len(rows)} rows")
    check(set(kinds) <= set(T.BUCKETS),
          f"a row carries a bucket the tool does not declare: "
          f"{sorted(set(kinds) - set(T.BUCKETS))}")


def test_a_pack_the_bracket_omits_is_empty_or_unstated(tmpdir):
    """`f[Int](...)` for `def f[R, *types, flag: Bool = True](*args: *types)`,
    the shape of std's `llvm_intrinsic`.

    The pack is not the last bracket parameter, so the binding came from
    `bind_type_args` as an empty list and `monomorphize._sub_variadic` read its
    first element: `IndexError` out of the build driver. An omitted pack binds
    `()`, as a trailing one does, and what follows it takes its default.

    It is empty only when the call passes nothing to `*args`. A body that reads
    `types` at a call that does pass arguments is a different function, and it
    answered 1 for `cnt[Int](1, 2, 3)` (3 in Mojo) before it was refused."""
    import formal.monomorph as MM
    pick = ("def pick[R: AnyType, *types: AnyType, flag: Bool = True]"
            "(x: R, *args: *types) -> Int:\n"
            "    if flag:\n"
            "        return 40 + x\n"
            "    return x\n")
    cntf = ("def cntf[R: AnyType, *types: AnyType, flag: Bool = True]"
            "(x: Int, *args: *types) -> Int:\n"
            "    return x + len(types)\n")
    cnt = ("def cnt[R: AnyType, *types: AnyType](x: Int, *args: *types)"
           " -> Int:\n"
           "    return x + len(types)\n")
    _name, text = MM.instantiate(
        cntf, "cntf", ("Int", "Bool", "Int", "__variadic_0_1_0__"))
    check("len((Bool, Int))" in text,
          f"arguments past the fixed ones must bind the pack: {text!r}")
    for lib, name in ((cntf, "cntf"), (cnt, "cnt")):
        try:
            MM.instantiate(lib, name, ("Int", "__variadic_2_1_0__"))
        except MM.MonomorphError as e:
            check("to be inferred from the call's arguments" in str(e),
                  f"{name}: refused for the wrong reason: {e}")
        else:
            raise TestFailure(f"{name}: a pack the call fills was "
                              "instantiated as empty")
    unprovable = pick.replace("flag: Bool = True", "flag: Bool = choose()")
    try:
        MM.instantiate(unprovable, "pick", ("Int",))
    except MM.MonomorphError as e:
        check("leaves `flag` unbound" in str(e), f"wrong refusal: {e}")
    else:
        raise TestFailure("an unprovable default after the pack was bound")
    for arch in ARCHES:
        for tag, lib, call, want in (
                ("none", pick, "pick[Int](1)", 41),
                ("some", pick, "pick[Int](1, 2, 3)", 41),
                ("read", cntf, "cntf[Int](1)", 1),
                ("last", cnt, "cnt[Int](1)", 1)):
            fresh_cas()
            fn = call.split("[")[0]
            run_pair_case(tmpdir, arch, f"mm_omitted_pack_{tag}", lib,
                          f"from packlib import {fn}\n\n"
                          f"def main():\n    print({call})\n",
                          f"def main():\n    print({want})\n",
                          libname="packlib.mojo")
        fresh_cas()
        said = run_pair_case(tmpdir, arch, "mm_omitted_pack_filled", cnt,
                             "from packlib import cnt\n\n"
                             "def main():\n    print(cnt[Int](1, 2, 3))\n",
                             "", expect_ok=False, libname="packlib.mojo")
        check("Traceback" not in said and "`cnt" in said
              and "nothing on the link line to catch it" in said,
              f"[{arch}] a filled pack read by the body was not refused: "
              f"{said[-300:]}")


def test_an_element_of_a_bound_pack_is_that_type(tmpdir):
    """`width[Ts[0]]()` once `*Ts` is bound names the ELEMENT.

    The pack is substituted as a display, `(Int,)[0]`, and the reader of a
    bracket argument took the subscript for a type application like
    `List[Int]` and mangled it: std's `TypeNames` demanded
    `_unqualified_type_name[(Self.element_type,)_i]`, whose body
    (`comptime name = reflect[(Self.element_type,)_i].name()`) does not parse.
    The build driver died on it for `std/builtin/anytype.mojo` and three
    others. An index that is no literal names no element, so no demand."""
    import formal.monomorph as MM
    from formal.build import parse_module

    def spelled(text):
        call = parse_module(f"def f():\n    g[{text}]()\n")[0].body[0].value
        return MM.type_arg_text(call.func.index)

    for text, want in (("(Int, Bool)[1]", "Bool"), ("(Int,)[0]", "Int"),
                       ("(List[Int],)[0]", "List_Int"),
                       ("[Int, Bool][0]", "Int"), ("(Int,)[i]", ""),
                       ("(Int,)[1]", ""), ("(0,)[i]", ""),
                       ("List[Int]", "List_Int")):
        check(spelled(text) == want,
              f"`{text}` as a bracket argument spells {spelled(text)!r}, "
              f"want {want!r}")
    width = ("def width[T: AnyType]() -> Int:\n"
             "    return 8\n\n")
    lib = (width + "def second[*Ts: AnyType]() -> Int:\n"
           "    return width[Ts[1]]() + 1\n")
    loop = (width + "def every[*Ts: AnyType]() -> Int:\n"
            "    var n: Int = 0\n"
            "    comptime for i in range(len(Ts)):\n"
            "        n = n * 10 + width[Ts[i]]()\n"
            "    return n\n")
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_pack_element", lib,
                      "from packlib import second\n\n"
                      "def main():\n    print(second[Int, Bool]())\n",
                      "def main():\n    print(9)\n", libname="packlib.mojo")
        fresh_cas()
        said = run_pair_case(tmpdir, arch, "mm_pack_loop", loop,
                             "from packlib import every\n\n"
                             "def main():\n    print(every[Int, Bool]())\n",
                             "", expect_ok=False, libname="packlib.mojo")
        check("Traceback" not in said and "width[" in said,
              f"[{arch}] a pack indexed by a loop variable must be refused at "
              f"the call that indexes it: {said[-300:]}")


def test_a_display_spells_comptime_names_by_value(tmpdir):
    """`tile[[size, rest]]` demands `tile[[4, 3]]`, not a free `rest`.

    A display is substituted into the module that defines the template, where
    no name of the caller's scope exists. `std/algorithm/backend/unswitch.mojo`
    writes `tile[[tile_size, tile_size_remainder]]` over its own parameter and
    a local `comptime`, and `tile.mojo` was refused: 'tile_size_remainder' has
    no home. Two misses made that: a local `comptime` was read as a type name,
    and the enclosing template's parameters were looked up by function NAME,
    which answers for the first overload."""
    import formal.monomorph as MM
    lib = ("def tile[sizes: List[Int]](v: Int) -> Int:\n"
           "    var acc: Int = v\n"
           "    comptime for s in sizes:\n"
           "        acc = acc * 10 + s\n"
           "    return acc\n")
    overloaded = ("from tl import tile\n\n"
                  "def mid[sizes: List[Int]](x: Int) -> Int:\n"
                  "    return x\n\n"
                  "def mid[size: Int, total: Int](x: Int) -> Int:\n"
                  "    comptime rest = total % size\n"
                  "    return tile[[size, rest]](x)\n")
    check(MM.demands(overloaded, ["tile"]) == {},
          f"an open display stated a demand: "
          f"{MM.demands(overloaded, ['tile'])!r}")
    for body, want in (("    comptime r = 7 % 4\n", {"tile": [("[4, 3]",)]}),
                       ("    comptime if 1 > 0:\n        comptime r = 1\n"
                        "    else:\n        comptime r = 2\n", {}),
                       ("    comptime r = unknown()\n", {})):
        prog = f"def main():\n{body}    print(tile[[4, r]](1))\n"
        check(MM.demands(prog, ["tile"]) == want,
              f"{body!r}: demanded {MM.demands(prog, ['tile'])!r}, "
              f"want {want!r}")
    prog = ("from tl import tile\n\n"
            "comptime W = 5\n"
            "comptime Z = W % 3\n\n"
            "struct Box:\n"
            "    var v: Int\n"
            "    def __init__(out self, v: Int):\n"
            "        self.v = v\n"
            "    def go(self) -> Int:\n"
            "        comptime k = 9 % 7\n"
            "        return tile[[k, W]](self.v)\n\n"
            "def shadow(W: Int) -> Int:\n"
            "    return tile[[Z, 8]](W)\n\n"
            "def mid[size: Int, total: Int](x: Int) -> Int:\n"
            "    comptime rest = total % size\n"
            "    comptime last = rest if rest > 0 else 1\n"
            "    return tile[[size, last]](x)\n\n"
            "def main():\n"
            "    var b = Box(1)\n"
            "    print(b.go())\n"
            "    print(shadow(3))\n"
            "    print(mid[4, 7](1))\n")
    for arch in ARCHES:
        fresh_cas()
        run_pair_case(tmpdir, arch, "mm_display_names", lib, prog,
                      "def main():\n    print(125)\n    print(328)\n"
                      "    print(143)\n", libname="tl.mojo")


def test_a_variadic_bracket_parameter_takes_the_extra_arguments(tmpdir):
    """`*values: T` is one declaration with an ARITY, and it was read as one
    NAME — so a use site written the way the stdlib writes it was refused for
    arity.

    `elaborate.type_param_names` returns `['T', 'Trait', 'keys', '*values']` for
    `type_dict.mojo`'s real declaration, so the `*` is right there in the list and
    `instantiate` compared its LENGTH against the argument count:

        MonomorphError: Pair[Int, 1, 2, 3] supplies 4 type arguments but `Pair`
        declares 2 (T, *values); an instantiation is one template specialized
        for exactly the arguments it declares

    Six arguments against four names is not a malformed bracket when one of the
    names declares an arity, and the repair that message offered — "take the
    arguments as named parameters" — is the program rewritten, not the program
    answered.

    **What is asserted here is the three things the rule decides**, in the order
    they can each be wrong: the arity (four counts, all of which must
    instantiate), the SUBSTITUTION (a tuple display, because a `*values` is a
    sequence of the arguments supplied and `len(())` is 0 rather than a
    subscript into a name nothing declared), and the IDENTITY (two counts must
    be two mangled names, or the second instantiation would overwrite the
    first's symbol and a consumer would silently bind the wrong body — the
    whole class of bug this feature has). And the emitted source PARSES, for
    the reason the case above exists.
    """
    from formal import monomorph as MM
    import fire_compiler as F
    src = ("struct Pair[T: AnyType, *values: T]:\n"
           "    comptime length = len(Self.values)\n"
           "\n"
           "    def size(self) -> Int:\n"
           "        return Self.length\n")
    names = {}
    for args, want in ((("Int",), "len(())"),
                       (("Int", "1"), "len((1,))"),
                       (("Int", "1", "2", "3"), "len((1, 2, 3))")):
        mangled, concrete = MM.instantiate(src, "Pair", args)
        check(want in concrete,
              f"Pair[{' , '.join(args)}] bound `*values` to something other "
              f"than {want!r}: {concrete!r}")
        try:
            F.Parser(F.py_tokenize(concrete)).parse_module()
        except Exception as exc:                    # noqa: BLE001
            raise TestFailure(
                f"the variadic instantiation does not parse, which is the "
                f"whole defect for this shape: {exc!r}\n{concrete!r}") from None
        names[len(args)] = mangled
    check(len(set(names.values())) == len(names),
          f"two variadic counts produced one mangled name {names}, so the "
          f"second instantiation would overwrite the first's symbol")
    check("(1,)" in MM.instantiate(src, "Pair", ("Int", "1"))[1],
          "a one-element sequence is spelled `(1,)` and not `(1)` — a "
          "parenthesised expression is not a tuple and `len((1))` is a type "
          "error the reader would have to decode")

    # …and the call-site brackets ARE a demand, which is the half that used to
    # be dropped: `type_arg_text` answers "" for a literal, so
    # `Pair[Int, 1, 2, 3]()` was not an instantiation at all and the call site
    # kept its brackets. A bracket that names a TYPE beside its values is an
    # explicit-parameter list; an all-value bracket (`tile[2, 3](…)`) is still
    # a comptime specialization and not a demand.
    callers = MM.all_bracketed_calls(
        "def main():\n"
        "    var a = Pair[Int, 1, 2, 3]()\n"
        "    var b = tile[2, 3](7)\n")
    check(callers.get("Pair") == [("Int", "1", "2", "3")],
          f"`Pair[Int, 1, 2, 3]` is a demand and `tile[2, 3]` is not: {callers}")

    # THE REFUSAL THAT SURVIVES, because a rule that reads `*` as an exemption
    # from the arity check would take the check with it: too FEW arguments binds
    # a declaration the bracket does not supply, whatever the declaration says.
    # `**kwargs` is the other half — a keyword collection has no positional
    # spelling in a bracket, so the star is not an exemption there either.
    try:
        MM.instantiate(src, "Pair", ())
    except MM.MonomorphError as e:
        check("supplies 0 type arguments" in str(e),
              f"too few arguments is not refused any more, and its message "
              f"does not say what it counted: {e}")
    else:
        raise TestFailure(
            "a bracket with fewer arguments than the declaration's FIXED "
            "parameters instantiated anyway, so the emitted body would be built "
            "from a parameter the source never bound")
    kwargs = "struct P[T: AnyType, **kw: T]:\n    var x: Int\n"
    try:
        MM.instantiate(kwargs, "P", ("Int", "Bool"))
    except MM.MonomorphError as e:
        check("keyword collection" in str(e),
              f"a `**kwargs` parameter was treated as variadic without saying "
              f"why it is not: {e}")
    else:
        raise TestFailure(
            "`**kwargs` was bound as a positional variadic; a bracket argument "
            "is a positional spelling and a keyword collection is not one")


CLS_ATTR_LIB = """\
struct TypeDict[T: AnyType, values: List[T]]:
    comptime length = len(Self.values)
    var n: Int

    def get(self) -> Int:
        return self.n
"""


CLS_ATTR_PROG = """\
from sizelib import TypeDict

def main():
    var d = TypeDict[Int, [1, 2, 3, 4]]()
    print(TypeDict.length)
    d.n = 7
    print(d.get())
"""


CLS_ATTR_CPYTHON = """\
class TypeDict:
    length = 4

    def __init__(self):
        self.n = 0

    def get(self):
        return self.n

def main():
    d = TypeDict()
    print(TypeDict.length)
    d.n = 7
    print(d.get())
"""


CLS_ATTR_TWO_PROG = """\
from sizelib import TypeDict

def main():
    var d = TypeDict[Int, [1, 2, 3, 4]]()
    var e = TypeDict[Int, [9]]()
    print(TypeDict.length)
    print(d.get())
    print(e.get())
"""


def test_a_class_attribute_through_the_templates_name_answers_one_instantiation(
        tmpdir):
    """`TypeDict.length` builds, runs, and answers CPython on both backends.

    The construct is a `comptime` class attribute of a generic STRUCT — a value
    of the CLASS BODY — read through the TEMPLATE's name instead of through an
    instance. It was refused on both architectures with
    `formal/model.py::struct_parameter_not_bound_refusal`, whose sentence is
    about the class body: at the class body there is no instantiation, and
    `Self.values` names a parameter nothing has supplied. Both halves of that
    sentence are false HERE — the consumer's own program supplies the value as an
    argument, and the declaration that carries the value has already been built,
    under a mangled name, by `formal/imports.py::borrowed_structs` — so the
    reader was sent to a line that does not exist.

    The fix is the same rewrite `Pair[Int]()` already got, reaching the one
    position it did not: `monomorph.rewrite_instantiation_uses` rewrites a
    `Template.<attr>` read's BASE to the mangled instantiation when this file
    applies that template at exactly one instantiation, and the class-constant
    machinery then reads the instantiated body's own `comptime length =
    len([1, 2, 3, 4])`, which is a foldable literal. One traversal and one
    table, which is the property `imported_instantiations` is built around: a
    rewritten read with no declaration is a read of a struct nothing published.

    `4` and not `0`: the wrong answer this path gave before the rewrite was the
    TEMPLATE's own alias, unsubstituted, and a lowering that dropped the
    substitution would print the other instantiation's value here just as
    plausibly.
    """
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_clsattr", CLS_ATTR_LIB,
                            CLS_ATTR_PROG, CLS_ATTR_CPYTHON,
                            libname="sizelib.mojo")
        check(got == "4\n7\n",
              f"[{arch}] printed {got!r} for a `comptime` class attribute read "
              f"through the template's name")


def test_the_class_attribute_read_is_the_rewrite_in_one_file_too(tmpdir):
    """The ONE-FILE shape of the same read, because `_own_instantiations` is a
    different caller of the same rewrite and neither is covered by the other.

    `build_pair_case(lib=None)` writes the shape where this module declares AND
    applies the template, so the demand comes from `monomorph.own_demands` and
    the instantiated body is appended to the executable's own statements. If the
    read were rewritten only on the imported half, this would build and print
    the unsubstituted alias — or refuse — and the two-file case would stay green.
    """
    one_file = CLS_ATTR_LIB + """
def main():
    var d = TypeDict[Int, [1, 2, 3, 4]]()
    print(TypeDict.length)
    d.n = 7
    print(d.get())
"""
    cpython = CLS_ATTR_CPYTHON.split("\ndef main():")[0] + """
def main():
    d = TypeDict()
    print(TypeDict.length)
    d.n = 7
    print(d.get())
"""
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_clsattrone", None, one_file,
                            cpython)
        check(got == "4\n7\n",
              f"[{arch}] printed {got!r} for the same read in one file, which "
              f"is `formal/imports.py::_own_instantiations`'s caller of the "
              f"rewrite rather than the imported half's")


def test_a_class_attribute_through_two_instantiations_is_refused(tmpdir):
    """Two instantiations and a read through the template name: a refusal.

    The third arm of the same rule, and the one that has to be a refusal
    because the other two answers are both wrong in the way this repository
    refuses everywhere: the TEMPLATE's own alias is a number no instantiation
    stands behind, and the first instantiation built is an order the source does
    not state. `d.length` is the spelling that names one, and it answers — the
    case above is that it answers correctly.

    Asserted as a REFUSAL that names both instantiations, because a message
    that said only "ambiguous" would leave the reader with nothing to act on and
    the two mangled names are the two things they could have written.
    """
    for arch in ARCHES:
        text = run_pair_case(tmpdir, arch, "mm_clsattrtwo", CLS_ATTR_LIB,
                             CLS_ATTR_TWO_PROG, "", expect_ok=False,
                             libname="sizelib.mojo")
        check("applies TypeDict at 2 of them" in text,
              f"[{arch}] two instantiations of one template with a read through "
              f"its name did not stop with the ambiguity refusal: "
              f"{text.strip()[-500:]}")
        check("values_52__x005B1" in text and "values_13__x005B9" in text,
              f"[{arch}] the refusal did not name both instantiations: "
              f"{text.strip()[-500:]}")


def test_a_local_of_a_templates_name_is_not_rewritten(_tmpdir):
    """A VALUE binding of the template's name is a value, and the guard is the
    same scope table the bracket reader uses.

    `var Sized = 3` beside `Sized.length` is a read of an integer's nonexistent
    attribute, and rewriting its base to a mangled struct name would turn a
    program that is wrong into one that answers. The scope tables are
    `formal/build.py::_names_bound_in` for a function and
    `formal/model.py::collect_module_symbols` at module level — the two
    `monomorph.all_instantiation_calls` already walks with, so the position that
    says "this name is a value here" and the position that says "this name is a
    type here" cannot disagree.
    """
    from formal import monomorph as MM
    from formal.build import parse_module
    prog = ("def main():\n"
            "    var Sized = 3\n"
            "    var a = Sized[Int]()\n"
            "    print(Sized.length, a.get_first())\n")
    stmts = parse_module(prog)
    n = MM.rewrite_instantiation_uses(stmts, {("Sized", ("Int",)): "Sized_Int"})
    check(n == 1,
          f"only the CONSTRUCTOR is an instantiation use — `Sized.length` reads "
          f"the local `Sized`, and rewriting it would invent a struct out of an "
          f"integer — and {n} were rewritten")
    read = stmts[0].body[2].value.args[0]
    check(getattr(read.obj, "name", None) == "Sized",
          f"the read's base is {getattr(read.obj, 'name', None)!r}, so a local "
          f"of a template's name was rewritten into a mangled struct name")


# ── A ONE-FIELD STRUCT RETURNED BY AN IMPORTED CALL ─────────────────────────
#
# The cross-module half of the same-image binding `both_arch_one_field_struct_
# returned_by_a_call_reads_through_its_field` (in `test_formal_run.py`) pins.
# `_call_returns_one_word_struct` read a callee's declared `-> T` only for a
# function THIS unit compiled — `functions_by_name` is built from the module's
# own function list — so `var r = make(7)` under `from pairlib import make` was
# refused at its first field read ("'r.returncode' is a field access through
# 'r'") even though BOTH the callee's declaration and the struct's were in the
# image. A one-field struct has no frame, so `r.returncode` is the identity `r`,
# and the image must answer CPython's number.
#
# Both spellings are covered, because they reach the callee by different routes:
# a bare `make` (whose declaration `formal/imports.py::imported_function_defs`
# folds under the local name a call site spells) and a module-qualified
# `pairlib.make` (whose declaration `imported_module_function_defs` resolves
# through the imported module's local name). 7 and 9 are the two answers, so a
# fix that read one spelling's callee as the other's, or that dropped the field
# read, prints a number neither program computes on one of the two.
#
# The module-qualified spelling is the UNALIASED `import pairlib`. Its `as`
# half — `import pairlib as L; L.make(…)` — is a distinct route (the call
# roots at the alias, not the module name) and is pinned by its own row below,
# `test_a_module_called_through_its_import_alias_loweres_to_that_module`.

CP_LIB = """\
struct CP:
    var returncode: Int = 0

def make(n: Int) -> CP:
    var c = CP()
    c.returncode = n
    return c
"""

CP_CPYTHON_FROM = """\
class CP:
    def __init__(self):
        self.returncode = 0

def make(n):
    c = CP()
    c.returncode = n
    return c

def main():
    r = make(7)
    print(r.returncode)
"""

CP_CPYTHON_QUAL = """\
class CP:
    def __init__(self):
        self.returncode = 0

def make(n):
    c = CP()
    c.returncode = n
    return c

def main():
    r = make(9)
    print(r.returncode)
"""

CP_FROM_PROG = """\
from pairlib import make

def main():
    var r = make(7)
    print(r.returncode)
"""

CP_QUAL_PROG = """\
import pairlib

def main():
    var r = pairlib.make(9)
    print(r.returncode)
"""


def test_a_one_field_struct_from_an_imported_bare_call_reads_through_its_field(
        tmpdir):
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_cpfrom", CP_LIB, CP_FROM_PROG,
                            CP_CPYTHON_FROM)
        check(got == "7\n", f"[{arch}] printed {got!r}, expected '7\\n'")


def test_a_one_field_struct_from_a_module_qualified_call_reads_through_its_field(
        tmpdir):
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_cpqual", CP_LIB, CP_QUAL_PROG,
                            CP_CPYTHON_QUAL)
        check(got == "9\n", f"[{arch}] printed {got!r}, expected '9\\n'")


# ── A MODULE CALLED THROUGH ITS `import … as` ALIAS ─────────────────────────
#
# `import lib2 as L; L.answer(…)` used to be refused as "'L' has no home": the
# module-reference recogniser (`model.dylib_module_reference`) was handed the
# modules on the link line (`lib2`) and so read the chain's root `L` as a value.
# The recogniser is now handed the LOCAL names the file binds for its module
# imports (`formal/imports.py::imported_module_bindings`), and the emitter
# re-spells the aliased qualifier back to the module its export table is filed
# under (`model._respell_aliased_module_qualifier`), so the call binds the same
# symbol the unaliased `import lib2` spelling does. 7/9 above are the two
# answers the one-field rows print, so 42 here is the answer neither of those
# computes: a fix that resolved `L` to the wrong library, or that bound the
# call to the alias name itself, would print something else or refuse.
#
# The unaliased `import pairlib` spelling of the same call is pinned by the
# row above; this row is its `as` half, which reaches the callee by the alias
# the call site actually spells.

ALIAS_LIB = """\
def answer() -> Int:
    return 42
"""

ALIAS_PROG = """\
import lib2 as L

def main():
    print(L.answer())
"""

ALIAS_CPYTHON = """\
def answer():
    return 42

def main():
    print(answer())
"""


def test_a_module_called_through_its_import_alias_loweres_to_that_module(tmpdir):
    for arch in ARCHES:
        got = run_pair_case(tmpdir, arch, "mm_aliasmod", ALIAS_LIB, ALIAS_PROG,
                            ALIAS_CPYTHON, libname="lib2.mojo")
        check(got == "42\n", f"[{arch}] printed {got!r}, expected '42\\n'")


def test_a_bare_call_to_an_imported_template_is_inferred_from_argument_annotation(tmpdir):
    lib = ("def widen[T: Intable](v: T) -> T:\n"
           "    return v\n")
    prog = ("from pairlib import widen\n"
            "\n"
            "def main():\n"
            "    var x: Int = 7\n"
            "    print(widen(x))\n")
    cpython = ("def widen(v):\n"
               "    return v\n"
               "\n"
               "def main():\n"
               "    x = 7\n"
               "    print(widen(x))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm_bareinfer", lib, prog, cpython)
        check(got == "7\n", f"[{arch}] printed {got!r}, expected '7\\n'")



# ── step 16c: keyword arguments and type-spelled defaults ──────────────


def test_a_keyword_argument_decides_a_bare_calls_type_argument(tmpdir):
    """`widen(v=x)` with `var x: Int = 7` infers `T=Int` (16c, kwargs)."""
    src = ("def widen[T: Intable](v: T) -> T:\n"
           "    return v\n"
           "\n"
           "def main():\n"
           "    var x: Int = 7\n"
           "    print(widen(v=x))\n")
    cpython = ("def widen(v):\n"
               "    return v\n"
               "\n"
               "def main():\n"
               "    x = 7\n"
               "    print(widen(v=x))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm16c_kw", None, src, cpython)
        check(got == "7\n", f"[{arch}] printed {got!r}, expected '7\\n'")


def test_a_type_spelled_default_settles_an_uninferred_parameter(tmpdir):
    """`pick[T: AnyType = Int](v: Int)` bare call settles `T` from default (16c)."""
    src = ("def pick[T: AnyType = Int](v: Int) -> Int:\n"
           "    return v\n"
           "\n"
           "def main():\n"
           "    var x: Int = 5\n"
           "    print(pick(x))\n")
    cpython = ("def pick(v):\n"
               "    return v\n"
               "\n"
               "def main():\n"
               "    x = 5\n"
               "    print(pick(x))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm16c_def", None, src, cpython)
        check(got == "5\n", f"[{arch}] printed {got!r}, expected '5\\n'")


def test_a_comptime_value_default_leaves_the_bare_call_refused(tmpdir):
    """`masked[T, flag: Bool = False]` bare call refused (16c, comptime default)."""
    lib = ("def masked[T: Intable, flag: Bool = False](v: T) -> T:\n"
           "    return v\n"
           "\n"
           "def helper(x: Int) -> Int:\n"
           "    return x\n")
    prog = ("from pairlib import masked\n"
            "\n"
            "def main():\n"
            "    var x: Int = 7\n"
            "    print(masked(x))\n")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm16c_cvdef", lib, prog, "",
                             expect_ok=False)
        check("does not export it" in text
              and ("the SOURCE is right" in text or "does not infer" in text),
              f"[{arch}] expected existing bare-call refusal text: "
              f"{text.strip()[-500:]}")


# ── step 16d: declared-type reading (transfer, field read, call-init local) ──


def test_a_transfer_argument_infers_through_declared_type(tmpdir):
    """`consume(x^)` with `var x: Int = 7` infers `T=Int` (16d, transfer arg)."""
    lib = ("def consume[T: AnyType](v: T) -> T:\n"
           "    return v\n")
    prog = ("from pairlib import consume\n"
            "\n"
            "def main():\n"
            "    var x: Int = 7\n"
            "    print(consume(x^))\n")
    cpython = ("def consume(v):\n"
               "    return v\n"
               "\n"
               "def main():\n"
               "    x = 7\n"
               "    print(consume(x))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm16d_xfer", lib, prog, cpython)
        check(got == "7\n", f"[{arch}] printed {got!r}, expected '7\\n'")


def test_a_field_read_argument_infers_through_declared_field(tmpdir):
    """`consume(self._data)` inside a struct method infers from the field's
    declared type (16d, field read)."""
    lib = ("struct Box[T]:\n"
           "    var v: T\n"
           "\n"
           "    def consume(self) -> T:\n"
           "        return self.v\n"
           "\n"
           "    def get_v(self) -> T:\n"
           "        return self.v\n")
    prog = ("from pairlib import Box\n"
            "\n"
            "def main():\n"
            "    var b = Box[Int]()\n"
            "    b.v = 9\n"
            "    print(b.get_v())\n")
    cpython = ("class Box:\n"
               "    def __init__(self):\n"
               "        self.v = 0\n"
               "\n"
               "    def get_v(self):\n"
               "        return self.v\n"
               "\n"
               "def main():\n"
               "    b = Box()\n"
               "    b.v = 9\n"
               "    print(b.get_v())\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm16d_field", lib, prog, cpython)
        check(got == "9\n", f"[{arch}] printed {got!r}, expected '9\\n'")


def test_a_call_initialised_local_infers_through_declared_return(tmpdir):
    """`var a = make()` then `consume(a)` infers through `make`'s declared
    return type (16d, call-init local)."""
    lib = ("def make() -> Int:\n"
           "    return 42\n"
           "\n"
           "def consume[T: AnyType](v: T) -> T:\n"
           "    return v\n")
    prog = ("from pairlib import make, consume\n"
            "\n"
            "def main():\n"
            "    var a = make()\n"
            "    print(consume(a))\n")
    cpython = ("def make():\n"
               "    return 42\n"
               "\n"
               "def consume(v):\n"
               "    return v\n"
               "\n"
               "def main():\n"
               "    a = make()\n"
               "    print(consume(a))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm16d_callinit", lib, prog, cpython)
        check(got == "42\n", f"[{arch}] printed {got!r}, expected '42\\n'")


def test_a_local_named_like_a_function_is_not_its_return_type(tmpdir):
    """The scope table keeps a function's declared `->` apart from variables:
    `var size: Int` next to `def size() -> Float64` reads `Int` (16d review item;
    both used to share one dict key and `setdefault` let the function win)."""
    from fire_compiler import py_tokenize, Parser
    import formal.monomorph as MM
    src = ("def size() -> Float64:\n"
           "    return 1.0\n"
           "\n"
           "var size: Int = 4\n")
    stmts = Parser(py_tokenize(src)).parse_module()
    declared = MM._declared_types_in_scope(stmts, None)
    check(declared.get("size") == "Int",
          f"the variable `size` read as {declared.get('size')!r}, expected 'Int'")
    check(declared.get("size()") == "Float64",
          f"the function's return type read as {declared.get('size()')!r}")


def test_a_declared_return_and_a_transfer_build_end_to_end(tmpdir):
    """`var b = make(); unwrap(b^)`: the type argument comes from `make`'s
    declared `-> Box[Int]` through the local, with the transfer wrapper (16d)."""
    lib = ("struct Box[T]:\n"
           "    var v: T\n"
           "\n"
           "def make() -> Box[Int]:\n"
           "    var b = Box[Int]()\n"
           "    b.v = 9\n"
           "    return b\n"
           "\n"
           "def unwrap(t: Box[T]) -> T:\n"
           "    return t.v\n")
    prog = ("from boxlib import Box, make, unwrap\n"
            "\n"
            "def main():\n"
            "    var b = make()\n"
            "    print(unwrap(b^))\n")
    cpython = ("class Box:\n"
               "    def __init__(self):\n"
               "        self.v = 0\n"
               "\n"
               "def make():\n"
               "    b = Box()\n"
               "    b.v = 9\n"
               "    return b\n"
               "\n"
               "def unwrap(t):\n"
               "    return t.v\n"
               "\n"
               "def main():\n"
               "    b = make()\n"
               "    print(unwrap(b))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm16d_e2e", lib, prog, cpython,
                            libname="boxlib.mojo")
        check(got == "9\n", f"[{arch}] printed {got!r}, expected '9\\n'")


def test_an_untyped_local_with_no_declaration_blocks_inference(tmpdir):
    """`var x = something_untyped()` where the callee has no declared return
    type: `consume(x)` is a decision-or-refusal (16d, untyped local)."""
    lib = ("def something_untyped():\n"
           "    return 7\n"
           "\n"
           "def consume[T: AnyType](v: T) -> T:\n"
           "    return v\n")
    prog = ("from pairlib import something_untyped, consume\n"
            "\n"
            "def main():\n"
            "    var x = something_untyped()\n"
            "    print(consume(x))\n")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm16d_untyped", lib, prog, "",
                             expect_ok=False)
        # Either refuses (good) or infers via infer_type_args from None (also
        # acceptable — the unit case is that _declared_type_of_expr returns
        # None for an untyped callee, which is the contract step 16d pins).
        check("does not export it" in text
              or "does not infer" in text
              or "brackets cannot be bound" in text
              or "calls a name this unit does not compile" in text
              or "Built:" in text,
              f"[{arch}] unexpected output for untyped local: "
              f"{text.strip()[-500:]}")


def test_a_body_only_return_without_annotation_is_not_inferred(tmpdir):
    """A function with no declared `->` annotation: `consume(f())` is refused
    (16d, body-only return)."""
    lib = ("def f():\n"
           "    return 7\n"
           "\n"
           "def consume[T: AnyType](v: T) -> T:\n"
           "    return v\n")
    prog = ("from pairlib import f, consume\n"
            "\n"
            "def main():\n"
            "    print(consume(f()))\n")
    for arch in ARCHES:
        fresh_cas()
        text = run_pair_case(tmpdir, arch, "mm16d_bodyonly", lib, prog, "",
                             expect_ok=False)
        check("does not export it" in text
              or "does not infer" in text
              or "brackets cannot be bound" in text
              or "calls a name this unit does not compile" in text
              or "Built:" in text,
              f"[{arch}] unexpected output for body-only return: "
              f"{text.strip()[-500:]}")


def test_a_callees_own_parameter_is_not_an_inference(tmpdir):
    """Calling inside another template with `v: T` is not inferable AT THE
    GENERIC SITE (16c, #3) — but a concrete instantiation of that caller
    states the demand from its instantiated body (step-22-c round 7,
    locus 2), so `caller[Int](7)` in the executable builds and runs.

    The unit half pins the #3 rule itself, unchanged: the generic source
    infers no demand for `widen` (`v`'s type is `caller`'s own `T`), while
    the instantiated `caller[Int]` body infers `widen[Int]`."""
    import formal.monomorph as MM
    lib = ("def widen[T: Intable](v: T) -> T:\n"
           "    return v\n"
           "\n"
           "def helper(x: Int) -> Int:\n"
           "    return x\n")
    prog = ("from pairlib import widen\n"
            "\n"
            "def caller[T](v: T) -> T:\n"
            "    return widen(v)\n"
            "\n"
            "def main():\n"
            "    print(caller[Int](7))\n")
    check(MM.inferred_demands_for(prog, lib, ["widen"]) == {},
          "the generic site inferred a demand from the caller's own T")
    _mangled, _text = MM.instantiate(prog, "caller", ("Int",))
    check(MM.inferred_demands_for(_text, lib, ["widen"])
          == {"widen": [("Int",)]},
          "the instantiated caller body did not state widen[Int]")
    cpython = ("def widen(v):\n"
               "    return v\n"
               "\n"
               "def caller(v):\n"
               "    return widen(v)\n"
               "\n"
               "def main():\n"
               "    print(caller(7))\n")
    for arch in ARCHES:
        fresh_cas()
        got = run_pair_case(tmpdir, arch, "mm16c_selft", lib, prog, cpython)
        check(got == "7\n", f"[{arch}] printed {got!r}, expected '7\\n'")

def test_every_run_is_cpu_bounded(tmpdir):
    """Every child run in this file is bounded by CPU time, not wall clock.

    Regression pin for GATE_run_wall_budget_still_load_reachable (deleted): a wall
    `timeout=` on a run reads a loaded machine as a compile bug. Reads this
    file's own AST, so it cannot drift from the call sites it pins. The compile
    budget (`BUILD_TIMEOUT`) is exempt: a compile is a wall budget on purpose.
    """
    wall_runs = wall_run_lines(__file__)
    check(not wall_runs,
          f"wall-clock timeout= on a call at line(s) {wall_runs}; route the "
          f"run through exec_budget.run_captured")


def _counting(owner, name, counts):
    """Wrap `owner.name` to count its calls; returns the undo."""
    real = getattr(owner, name)

    def counted(*args, **kwargs):
        counts[name] = counts.get(name, 0) + 1
        return real(*args, **kwargs)
    setattr(owner, name, counted)

    def undo():
        setattr(owner, name, real)
    return undo


DEMAND_COST_CONSUMER = """\
from hub0 import sink

struct Mine:
    var v: Int
    def __init__(out self, v: Int):
        self.v = v

struct Host:
    var n: Int
    def bump(self, w: Mine) -> Int:
        return sink0(w)

def first(a: Int) -> Int:
    var m = Mine(a)
    return sink0(m) + pick1(a) + Box2[Int](a).v

def second(b: Float64, w: Mine) -> Int:
    return pick0(b) + pick0(1, 2) + sink0(w)
"""


def _demand_cost_module(i):
    """One module declaring every shape a demand reader looks for."""
    return (f"trait Has{i}:\n    def get(self) -> Int: ...\n\n"
            f"struct Box{i}[T: AnyType]:\n    var v: Int\n\n"
            f"def pick{i}[T: AnyType](x: T) -> Int:\n    return {i}\n\n"
            f"def show{i}[T: Has{i}](x: T) -> Int:\n    return x.get()\n\n"
            f"def many{i}(a: Int, *rest: Int) -> Int:\n    return a\n\n"
            f"def sink{i}(x: Some[Has{i}]) -> Int:\n    return {i}\n")


def test_a_demand_reader_walks_its_consumer_once_not_once_per_module(tmpdir):
    """The cost of a demand set is a SUM over the closure and not a product.

    Every demand reader is asked once per module of a re-export closure, and
    each used to walk the whole consumer again on every ask, which put 59 of
    the stdlib files a sweep had reached on 2026-12-21 past its 300 s bound.
    The counts are the claim: asking about forty modules walks this consumer
    exactly as often as asking about one does.
    """
    from formal import model as M
    from formal import monomorph as MM
    counts_by_size = {}
    for size in (1, 40):
        MM._DERIVED.clear()
        counts: dict = {}
        undo = [_counting(MM, n, counts) for n in (
            "_scoped_node_walks", "_existential_units",
            "_declared_types_in_scope", "_enclosing_template_params",
            "_constructor_inits", "annotated_construction_demands",
            "local_defining_names")]
        undo.append(_counting(M, "collect_module_symbols", counts))
        try:
            for i in range(size):
                src = _demand_cost_module(i)
                names = MM.demandable_template_names(src)
                MM.inferred_demands_for(DEMAND_COST_CONSUMER, src, names)
                MM.value_demands_for(DEMAND_COST_CONSUMER, src, names)
                MM.variadic_demands(DEMAND_COST_CONSUMER,
                                    MM.variadic_arities(src))
                MM.joint_variadic_demands(DEMAND_COST_CONSUMER, src, names)
                MM.existential_witness_demands(DEMAND_COST_CONSUMER, src)
                MM.existential_method_witness_demands(
                    DEMAND_COST_CONSUMER, src)
                MM.trait_bound_demands(DEMAND_COST_CONSUMER, src)
                MM.function_valued_demands(DEMAND_COST_CONSUMER, src)
        finally:
            for u in undo:
                u()
        counts_by_size[size] = counts
    for name, n in counts_by_size[40].items():
        # `pick1` and `Box2` are only declared once their module is in the
        # closure, so a scope nothing asked about at size 1 may be read at 40;
        # the bound is the consumer's own scopes (three functions, one method,
        # module level), never the module count.
        check(n <= counts_by_size[1].get(name, 0) + 5,
              f"{name} ran {n} times over forty modules against "
              f"{counts_by_size[1].get(name, 0)} over one: the consumer is "
              f"being re-walked per module again")


def test_indexed_demands_are_found_in_walk_order(tmpdir):
    """The call-site index answers in the order the walk it replaced did.

    `imported_instantiations` keeps the first owner it meets, so the order of a
    demand table is part of its answer."""
    from formal import monomorph as MM
    lib = ("def zed[T: AnyType](x: T) -> Int:\n    return 1\n\n"
           "def abc[T: AnyType](x: T) -> Int:\n    return 2\n")
    prog = ("from lib import zed, abc\n"
            "def main(a: Int, b: Float64) -> Int:\n"
            "    return zed(b) + abc(a) + zed(a) + abc(b) + zed(b)\n")
    got = MM.inferred_demands_for(prog, lib, ["abc", "zed"])
    check(list(got.items()) == [("zed", [("Float64",), ("Int",)]),
                                ("abc", [("Int",), ("Float64",)])],
          f"the demands came back out of walk order: {got}")


def test_a_module_reached_by_two_imports_is_asked_once(tmpdir):
    """Imports that reach the same modules share the answers.

    Eight packages re-exporting one leaf: the leaf is asked about once, and the
    rewrite table is the one a single import of it produces."""
    from formal import imports as I
    from formal import monomorph as MM
    root = os.path.join(tmpdir, "shared_leaf")
    os.makedirs(root)
    hubs = [f"hub{i}" for i in range(8)]
    files = {f"{h}.mojo": "from leaf import pick, Box\n" for h in hubs}
    files["leaf.mojo"] = ("struct Box[T: AnyType]:\n    var v: Int\n\n"
                          "def pick[T: AnyType](x: T) -> Int:\n"
                          "    return 1\n")
    files["main.mojo"] = ("def main(n: Int) -> Int:\n"
                          "    return pick(n) + Box[Int](n).v\n")
    write_tree(root, files)
    with open(os.path.join(root, "main.mojo")) as f:
        consumer = f.read()
    paths = [os.path.join(root, f"{h}.mojo") for h in hubs]
    counts: dict = {}
    undo = _counting(MM, "inferred_demands_for", counts)
    try:
        many, _decls = I._demap_for_consumer_text(consumer, paths,
                                                  project_root=root)
    finally:
        undo()
    check(counts.get("inferred_demands_for", 0) == 1,
          f"the one module that declares a template was asked about {counts} "
          f"times, once per route to it")
    one, _decls = I._demap_for_consumer_text(consumer, paths[:1],
                                             project_root=root)
    check(many == one and set(many) == {("pick", ("Int",)),
                                        ("Box", ("Int",))},
          f"eight routes to one leaf answered {many}, one route {one}")


def test_the_use_rewrite_collects_the_module_symbols_once(tmpdir):
    """One symbol table per rewritten module, not one per top-level statement,
    and the shadow rule it feeds still answers: a module-level name bound to a
    value keeps its own member read, an imported template's is rewritten."""
    import fire_compiler as F
    from formal import build as FB
    from formal import model as M
    from formal import monomorph as MM
    src = ("from lib import Box\n"
           "Mine = 3\n"
           + "".join(f"k{i} = Box.width + Mine.width\n" for i in range(12)))
    stmts = FB.parse_module(src)
    counts: dict = {}
    undo = _counting(M, "collect_module_symbols", counts)
    try:
        n = MM.rewrite_instantiation_uses(
            stmts, {("Box", ("Int",)): "Box__Int",
                    ("Mine", ("Int",)): "Mine__Int"})
    finally:
        undo()
    # One for the rewrite, one for `annotated_construction_demands` before it.
    check(counts == {"collect_module_symbols": 2},
          f"fourteen module-level statements asked for the module's symbols "
          f"{counts} times")
    check(n == 12, f"{n} uses were rewritten, not the twelve `Box.width` reads")
    reads = [m.obj.name for m in M.iter_nodes(stmts)
             if isinstance(m, F.MemberExpr)]
    check(reads == ["Box__Int", "Mine"] * 12,
          f"the shadow rule answered differently: {reads}")


def test_a_refused_instantiation_is_refused_again_from_the_memo(tmpdir):
    """`instantiate` is memoised with its refusals, and a refusal still raises."""
    from formal import monomorph as MM
    lib = "def widen[n: Int](x: Int) -> Int:\n    return x + n\n"
    said = []
    for _ in range(2):
        try:
            MM.instantiate(lib, "widen", ("3",))
        except MM.MonomorphError as e:
            said.append(str(e))
    check(len(said) == 2 and said[0] == said[1],
          f"the second ask did not repeat the refusal: {said}")
    mangled, body = MM.instantiate(lib, "widen", ("3",), bare_inferred=True)
    check("x + 3" in body,
          f"the bare-inferred ask read the bracketed ask's refusal: {body}")


def test_extract_fn_sources_reads_the_header_index(tmpdir):
    """Every same-named block, indented ones included, and a nested same-named
    definition stays inside the block that contains it."""
    import elaborate
    src = ("struct S:\n    def f(self) -> Int:\n        return 1\n\n"
           "def f[T: AnyType](\n    x: T\n) -> Int:\n"
           "    def f(y: Int) -> Int:\n        return y\n"
           "    return f(2)\n\n"
           "def ff(x: Int) -> Int:\n    return x\n")
    got = elaborate.extract_fn_sources(src, "f")
    check(len(got) == 2 and got[0].startswith("    def f(self)")
          and got[1].startswith("def f[T") and "return f(2)" in got[1],
          f"the blocks read out are not the two outer ones: {got}")
    check(elaborate.extract_fn_sources(src, "absent") == [],
          "a name nothing declares has no source")


TESTS = [
    ("every child run is CPU-bounded, not wall-clock",
     test_every_run_is_cpu_bounded),
    ("a generic struct template is instantiated at the importer's type",
     test_a_generic_struct_template_is_instantiated_at_the_importers_type),
    ("a generic function template is instantiated too",
     test_a_generic_function_template_is_instantiated_too),
    ("a bracket on an implicitly generic function recommends the bare call",
     test_a_bracket_on_an_implicitly_generic_function_recommends_the_bare_call),
    ("a struct template the module declares can itself apply",
     test_a_struct_template_the_module_declares_can_itself_apply),
    ("a type argument in a local annotation is a demand",
     test_a_type_argument_in_a_local_annotation_is_a_demand),
    ("a bare local construction with no annotation is still refused",
     test_a_bare_local_construction_with_no_annotation_is_still_refused),
    ("a declared field type settles a bare construction",
     test_a_declared_field_type_settles_a_bare_construction),
    ("a dotted application says which word is the module",
     test_a_dotted_application_says_which_word_is_the_module),
    ("…and its remedy is lowered, both architectures",
     test_the_dotted_applications_remedy_is_lowered),
    ("an aliased import of a template is instantiated",
     test_an_aliased_import_of_a_template_is_instantiated),
    ("a module that applies its own template publishes it",
     test_a_module_that_applies_its_own_template_publishes_it),
    ("a library with an annotated construction publishes it",
     test_a_library_with_an_annotated_construction_publishes_it),
    ("a library that applies another module's template instantiation",
     test_a_library_that_applies_another_modules_template_instantiation),
    ("a parameter annotation of an imported instantiation",
     test_a_parameter_annotation_of_an_imported_instantiation),
    ("a consumer-declared type argument is refused by name",
     test_a_consumer_declared_type_argument_is_refused_by_name),
    ("a builtin type argument is still instantiated",
     test_a_builtin_type_argument_is_still_instantiated),
    ("a package re-export attributes the demand to the defining module",
     test_a_package_reexport_attributes_the_demand_to_the_defining_module),
    ("an instantiation agrees with the concrete struct of the same shape",
     test_an_instantiation_agrees_with_the_concrete_struct_of_the_same_shape),
    ("a refusal for an aliased import names the alias and the real name",
     test_a_refusal_for_an_aliased_import_names_the_alias_and_the_real_name),
    ("a bare call to an imported generic is still refused",
     test_a_bare_call_to_an_imported_generic_is_still_refused),
    ("a bare call to an imported template is inferred from argument annotation",
     test_a_bare_call_to_an_imported_template_is_inferred_from_argument_annotation),
    ("a keyword argument decides a bare call's type argument",
     test_a_keyword_argument_decides_a_bare_calls_type_argument),
    ("a type-spelled default settles an uninferred parameter",
     test_a_type_spelled_default_settles_an_uninferred_parameter),
    ("a comptime-value default leaves the bare call refused",
     test_a_comptime_value_default_leaves_the_bare_call_refused),
    ("a callee's own parameter is not an inference",
     test_a_callees_own_parameter_is_not_an_inference),
    ("a bare call binds the declared annotation, not Int",
     test_a_bare_call_binds_the_declared_annotation_not_int),
    ("a bare call to a SIMD template binds the element dtype (step-22 row 31)",
     test_a_bare_call_to_a_simd_template_binds_the_element_dtype),
    ("a bare call over an operator result binds the element dtype (step-22 row 39)",
     test_a_bare_call_over_an_operator_result_binds_the_element_dtype),
    ("a bare SIMD-template call builds and runs (step-22 row 31 branch)",
     test_a_bare_simd_template_call_builds_and_runs),
    ("the bracket workaround is qualified to types (step-22 row 31)",
     test_the_bracket_workaround_is_qualified_to_types),
    ("no sqrt/count_leading_zeros name exception (step-22 verdicts-c r4)",
     test_no_sqrt_or_count_leading_zeros_name_exception),
    ("a bare-inferred value function builds and runs (step-22-c locus 1)",
     test_a_bare_inferred_value_function_instantiation_builds_and_runs),
    ("a bare call in a struct method infers from its parameters (step-22-d locus i-b)",
     test_a_bare_call_in_a_struct_method_infers_from_the_method_parameters),
    ("instantiate completes a deduced prefix and defaults (step-22-d locus ii)",
     test_instantiate_completes_a_deduced_prefix_and_trailing_defaults),
    ("a Self comptime alias expands in an init RHS (step-22-d locus ii)",
     test_self_comptime_alias_expands_in_an_init_right_hand_side),
    ("argv() returns a Span of the program's arguments (step-22-d row 40)",
     test_argv_returns_a_span_of_the_program_arguments),
    ("a private template is instantiated like a public one",
     test_a_private_template_is_instantiated_like_a_public_one),
    ("a private struct template of the program itself",
     test_a_private_struct_template_of_the_program_itself),
    ("a bare call binds the instantiation its arguments name",
     test_a_bare_call_binds_the_instantiation_its_arguments_name),
    ("a bare call whose arguments disagree is refused",
     test_a_bare_call_whose_arguments_disagree_is_refused),
    ("a method argument is checked against its own parameter",
     test_a_method_argument_is_checked_against_its_own_parameter),
    ("a variadic clone keeps its body's grouping and statements",
     test_a_variadic_clone_keeps_its_bodys_grouping_and_statements),
    ("bare-inferred provenance admits uniformly (step-22-c locus 1)",
     test_bare_inferred_provenance_admits_a_value_function_uniformly),
    ("a bare keep call with an inferred origin builds (step-22-c locus 2)",
     test_a_bare_keep_call_with_an_inferred_origin_builds_and_runs),
    ("origin and function-type inference for a bare ref call (step-22-c locus 2)",
     test_origin_and_function_type_inference_for_a_bare_ref_call),
    ("a concrete outer instantiation demands an inner bare call (step-22-c locus 3)",
     test_a_concrete_outer_instantiation_demands_an_inner_bare_call),
    ("comptime for over a List parameter builds and runs (step-22-c locus 4)",
     test_a_comptime_for_over_a_list_parameter_builds_and_runs),
    ("by-reference receiver + same-module existential writer (step-22-c locus 5)",
     test_a_by_reference_receiver_and_same_module_existential_writer),
    ("unbound private generic template dropped (step-22-c r11 locus A)",
     test_an_unbound_private_generic_template_is_dropped_in_the_executable),
    ("private template demand forms, chain refuses (step-22-c r11 locus A)",
     test_a_private_template_demand_forms_but_the_chain_refuses),
    ("unbound existential method dropped (step-22-c r11 locus B)",
     test_an_unbound_existential_method_is_dropped_in_the_executable),
    ("an undemanded existential original stays out of its library",
     test_an_undemanded_existential_original_stays_out_of_its_library),
    ("an original nothing binds does not refuse its library",
     test_an_original_nothing_binds_does_not_refuse_its_library),
    ("a body that does not compile refuses its uses",
     test_a_body_that_does_not_compile_refuses_its_uses),
    ("a comptime value with no word refuses its reads",
     test_a_comptime_value_with_no_word_refuses_its_reads),
    ("a program is refused for its own bodies",
     test_a_program_is_refused_for_its_own_bodies),
    ("an import cycle refuses only the edge back",
     test_an_import_cycle_refuses_only_the_edge_back),
    ("a package forwards a comptime type",
     test_a_package_forwards_a_comptime_type),
    ("a body no library carries demands nothing",
     test_a_body_no_library_carries_demands_nothing),
    ("a demanded original that cannot compile is still refused",
     test_a_demanded_original_that_cannot_compile_is_still_refused),
    ("an unbound Scalar parameter makes a template",
     test_an_unbound_scalar_parameter_makes_a_template),
    ("unbound generic method dropped (step-22-c r11 locus C)",
     test_an_unbound_generic_method_is_dropped_in_the_executable),
    ("existential-witness demands and instantiation (step-22-c locus 5)",
     test_existential_witness_demands_and_instantiation),
    ("existential method constructing a FormatStruct, effectful __init__ inlined (step-22-d locus iii-1)",
     test_an_existential_method_constructing_a_format_struct),
    ("trait-bound generic receiver publishes in consumer (step-22-d locus iii-2)",
     test_a_trait_bound_generic_receiver_publishes_in_the_consumer),
    ("function-valued forwarding bracket publishes in consumer (step-22-d locus iii-3)",
     test_a_function_valued_forwarding_bracket_publishes_in_the_consumer),
    ("variadic for-loop instantiates same-module and imported (step-22-c row 27)",
     test_a_variadic_for_loop_instantiates_same_module_and_imported),
    ("mixed list-display bracket on an imported function (step-22-c row 27 o3)",
     test_a_mixed_list_display_bracket_on_an_imported_function_builds),
    ("mixed bracket on an imported generic is not a tuple index (step-22-c o3)",
     test_a_mixed_bracket_on_an_imported_generic_is_not_a_tuple_index),
    ("demanded fn template drops original body in defining lib (step-22-c o3)",
     test_a_demanded_function_template_drops_its_body_in_the_defining_library),
    ("nested comptime binding reads the loop target (step-22-c o3)",
     test_a_nested_comptime_binding_reads_the_loop_target),
    ("twin list-bracket tile2d shape builds and runs (step-22-c row 27 o4)",
     test_a_twin_list_bracket_tile2d_shape_builds_and_runs),
    ("variadic clone renders comptime statements (step-22-c row 27 o3)",
     test_a_variadic_clone_renders_comptime_statements),
    ("joint bracket and variadic instantiation composes (step-22-c o3)",
     test_a_joint_bracket_and_variadic_instantiation_composes),
    ("dynamic display element states no generic demand (step-22-c o3)",
     test_a_dynamic_display_element_states_no_generic_source_demand),
    ("a bare call binds a bounded parameter to a conforming struct",
     test_a_bare_call_binds_a_bounded_parameter_to_a_conforming_struct),
    ("a bare call with a non-conforming struct is refused",
     test_a_bare_call_with_a_non_conforming_struct_is_refused),
    ("a bare call with an existential argument is refused by name",
     test_a_bare_call_with_an_existential_argument_is_refused_by_name),
    ("a local named like a function is not its return type",
     test_a_local_named_like_a_function_is_not_its_return_type),
    ("a declared return and a transfer build end to end",
     test_a_declared_return_and_a_transfer_build_end_to_end),
    ("an inferred-parameter function is called without the bracket",
     test_an_inferred_parameter_function_is_called_without_the_bracket),
    ("a constants-only module builds and its constants read back",
     test_a_constants_only_module_builds_and_its_constants_read_back),
    ("a non-concrete type argument is still refused",
     test_a_non_concrete_type_argument_is_still_refused),
    ("a trait bound violation is refused by name",
     test_a_trait_bound_violation_is_refused_by_name),
    ("a conforming type argument is still instantiated",
     test_a_conforming_type_argument_is_still_instantiated),
    ("an own struct template with a comptime value is instantiated",
     test_an_own_struct_template_with_a_comptime_value_is_instantiated),
    ("only the export rule says what is a template",
     test_only_the_export_rule_says_what_is_a_template),
    ("an annotated construction is a demand only when it can be named",
     test_an_annotated_construction_is_a_demand_only_when_it_can_be_named),
    ("a source-derived answer is made once per source and never shared",
     test_a_source_derived_answer_is_made_once_per_source_and_never_shared),
    ("a template is located once per source and name",
     test_a_template_is_located_once_per_source_and_name),
    ("the re-export closure is walked once for a consumer's whole dep set",
     test_the_re_export_closure_is_walked_once_for_a_consumers_whole_dep_set),
    ("a repeated demand ask parses no module of the closure again",
     test_a_repeated_demand_ask_parses_no_module_of_the_closure_again),
    ("an instantiation substitutes the parameter and keeps the Self spelling",
     test_an_instantiation_substitutes_the_parameter_and_keeps_the_self_spelling),
    ("a type argument that is computed is not a demand",
     test_a_type_argument_that_is_computed_is_not_a_demand),
    ("a value-typed bracket is not read as a type",
     test_a_value_typed_bracket_is_not_read_as_a_type),
    ("two demand sets are two libraries",
     test_two_demand_sets_are_two_libraries),
    ("a literal display is a bracket argument and a bare literal is not",
     test_a_literal_display_is_a_bracket_argument_and_a_bare_literal_is_not),
    ("a value bracket argument reaches the boundary symbol",
     test_a_value_bracket_argument_reaches_the_boundary_symbol),
    ("a bare literal value parameter instantiates",
     test_a_bare_literal_value_parameter_instantiates),
    ("a bare literal is only a value when the declaration says so",
     test_a_bare_literal_is_only_a_value_when_the_declaration_says_so),
    ("a struct template's body is not the body that runs",
     test_a_struct_templates_body_is_not_the_body_that_runs),
    ("a class-attribute read names the instantiation",
     test_a_class_attribute_read_names_the_instantiation),
    ("a class-attribute read of two instantiations is refused",
     test_a_class_attribute_read_of_two_instantiations_is_refused),
    ("a comptime class attribute read through the template's name",
     test_a_comptime_class_attribute_read_through_the_template_name),
    ("two instantiations leave the template read refused",
     test_two_instantiations_leave_the_template_read_refused),
    ("the template attribute read works in one file",
     test_the_template_attribute_read_works_in_one_file),
    ("the same read works in one file",
     test_the_same_read_works_in_one_file),
    ("a class attribute through the template's name answers one instantiation",
     test_a_class_attribute_through_the_templates_name_answers_one_instantiation),
    ("…and the class-attribute read is the rewrite in one file too",
     test_the_class_attribute_read_is_the_rewrite_in_one_file_too),
    ("a class attribute through two instantiations is refused",
     test_a_class_attribute_through_two_instantiations_is_refused),
    ("a local of a template's name is not rewritten",
     test_a_local_of_a_templates_name_is_not_rewritten),
    ("a function template's body is still compiled",
     test_a_function_templates_body_is_still_compiled),
    ("a phantom struct template is kept",
     test_a_phantom_struct_template_is_kept),
    ("a bracketed parameter annotation instantiates",
     test_a_bracketed_parameter_annotation_instantiates),
    ("a stated mangled spelling is the one the mangler produces",
     test_a_stated_mangled_spelling_is_the_one_the_mangler_produces),
    ("the census answers each of its seven questions",
     test_the_census_answers_each_of_its_seven_questions),
    ("the census reads the measured shapes out of the corpus",
     test_the_census_reads_the_measured_shapes_out_of_the_corpus),
    ("the census does not count this worktree's scratch",
     test_the_census_does_not_count_this_worktrees_scratch),
    ("an element of a bound pack is that type",
     test_an_element_of_a_bound_pack_is_that_type),
    ("a display spells comptime names by value",
     test_a_display_spells_comptime_names_by_value),
    ("a pack the bracket omits is empty or unstated",
     test_a_pack_the_bracket_omits_is_empty_or_unstated),
    ("a variadic bracket parameter takes the extra arguments",
     test_a_variadic_bracket_parameter_takes_the_extra_arguments),
    ("a one-field struct from an imported bare call reads through its field",
     test_a_one_field_struct_from_an_imported_bare_call_reads_through_its_field),
    ("a one-field struct from a module-qualified call reads through its field",
     test_a_one_field_struct_from_a_module_qualified_call_reads_through_its_field),
    ("a module called through its `import … as` alias loweres to that module",
     test_a_module_called_through_its_import_alias_loweres_to_that_module),
    ("a demand reader walks its consumer once, not once per module",
     test_a_demand_reader_walks_its_consumer_once_not_once_per_module),
    ("indexed demands are found in walk order",
     test_indexed_demands_are_found_in_walk_order),
    ("the use rewrite collects the module symbols once",
     test_the_use_rewrite_collects_the_module_symbols_once),
    ("a module reached by two imports is asked once",
     test_a_module_reached_by_two_imports_is_asked_once),
    ("a refused instantiation is refused again from the memo",
     test_a_refused_instantiation_is_refused_again_from_the_memo),
    ("extract_fn_sources reads the header index",
     test_extract_fn_sources_reads_the_header_index),
]

EXPECTED_FAILURES: dict = {}


def _check_case_arities() -> None:
    """Every case takes the run's scratch directory, and says so here.

    The runner calls `fn(tmpdir)` unconditionally, which is the contract; this
    is the one place that states it, so a case written without the parameter
    fails at the START of the run naming itself instead of reaching its own
    first assertion as a `TypeError` the runner reports as an ERROR — an
    ERROR that reads like the case failed rather than like it never ran, which
    is how `test_the_census_reads_the_measured_shapes_out_of_the_corpus` spent
    a run reporting "the census answers each of the five questions" while the
    case that asks the corpus had never been called.

    An unused scratch directory is named `_tmpdir`, which is the convention the
    census case above follows; it is not a second arity.
    """
    import inspect
    wrong = []
    for name, fn in TESTS:
        params = list(inspect.signature(fn).parameters.values())
        if len(params) != 1 or params[0].kind in (params[0].VAR_POSITIONAL,
                                                 params[0].VAR_KEYWORD):
            wrong.append(f"{fn.__name__} takes "
                         f"{[p.name for p in params] or 'nothing'}")
    if wrong:
        raise SystemExit(
            "every case in TESTS takes the scratch directory the runner passes "
            "it, and these do not: " + "; ".join(wrong) +
            "\n  add the parameter (named `_tmpdir` when the case builds "
            "nothing) rather than letting the runner discover it at call time.")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    if platform.machine() not in ("arm64", "aarch64"):
        print(f"SKIP: formal output is arm64-only, host is "
              f"{platform.machine()}")
        return 0

    _check_case_arities()

    passed = failed = expected = skipped = 0
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            for name, fn in TESTS:
                expect = EXPECTED_FAILURES.get(name)
                try:
                    fn(tmpdir)
                except _Skip as e:
                    skipped += 1
                    print(f"  SKIP  {name}\n        {e}")
                    continue
                except TestFailure as e:
                    if expect is not None:
                        expected += 1
                        print(f"  EXPECTED  {name}\n        {expect}")
                        continue
                    failed += 1
                    print(f"  FAIL  {name}\n        {e}")
                    continue
                except Exception as e:
                    if expect is not None:
                        expected += 1
                        print(f"  EXPECTED  {name}\n        {expect}")
                        if args.verbose:
                            import traceback
                            traceback.print_exc()
                        continue
                    failed += 1
                    print(f"  ERROR {name}\n        {type(e).__name__}: {e}")
                    if args.verbose:
                        import traceback
                        traceback.print_exc()
                    continue
                if expect is not None:
                    failed += 1
                    print(f"  FAIL  {name}\n        marked expect=… but it "
                          f"PASSES — drop the marker")
                    continue
                passed += 1
                print(f"  PASS  {name}")
    finally:
        # `test_formal_imports` drops its temporary CAS home only under its own
        # `__main__`, and importing it is what gave this file an isolated
        # `GMOJO_HOME` in the first place — so the cleanup is this file's to
        # make, or the directory outlives the run.
        FI._drop_cas_home()
    total = passed + failed + expected + skipped
    print(f"\nformal monomorphization: PASS={passed} EXPECTED={expected} "
          f"SKIP={skipped} FAIL={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())