#!/usr/bin/env python3
"""A statically sized `*` spread is an ordinary positional argument.

`f(*[a, b])` and `f(*(a, b))` have a compile-time arity: they are exactly the
argument list `f(a, b)`. Two mechanisms keep that true through lowering. The
free-function path expands a spread into per-element pairs and tags each pair
with its kind (`lower_call_arg_pairs` returns `(pairs, kinds)`; the binder and
packer read the kinds instead of indexing `node.args` against `arg_pairs`
1:1), and every entry point that lowers arguments WITHOUT that path --
`_lower_named_call`, the statement-level call path, `_gen_print`, the
struct-method path, the container-method leaves, the parameter-evidence
collectors -- applies the one-call expansion
(`calls_shared.expand_static_star_call_args`) before binding.

The failure modes these pin, measured before the expansions existed:

  * `add3(*[1], *[2, 3])` bound correctly only by coincidence -- three pairs
    for two source arguments happened to match the callee's three parameters,
    so nothing ever interpreted a pair as belonging to a source argument;
  * a `*args` callee walked `node.args` in step with `arg_pairs` and ran off
    its end (`IndexError` in the reference compiler);
  * `f(*[1], *[2])` and `f(*[1.5], *[2.5])` had as many pairs as source
    arguments, so the sole-spread packer treated an element pair as an
    iterable: a SIGSEGV, or raw double bits printed for `1.5 2.5`;
  * the statement-level call path did not expand at all, so
    `label(*["a", "-"], **{"tail": ""})` handed the kwargs dict to `tail`.

Each program is compiled with the reference GIMPLE backend and run; stdout
and exit code must equal CPython's on the same text. Every case here failed
before the fix and passes after it (funcs/28's own integer shapes were
already right, which is why the earlier arm looked harmless).

A METHOD callee (`"-".join(*[["a", "b"]])`, `xs.append(*[2])`) takes a path
the free-function entry points do not cover -- its `MemberExpr` callee may
name an imported struct constructor whose splat binder owns the CPython
arity TypeErrors -- and the container-method lowerings read the argument
nodes directly, so `emit_methods._method_call_args` expands the spread at
each of those lowerings. The `method_callee_*` programs pin that; every one
of them differed from CPython before that expansion.

The second half is the CROSS-MODULE boundary: a bare name bound by
`from xdefn import C` may be a struct constructor in another module, whose
splat binder (`_bind_call_with_star_splat`) owns the CPython arity
TypeErrors. Every expansion site sits AFTER struct-constructor dispatch, so
that case keeps its splat, and the call-site type evidence still reads the
spread's ELEMENTS — see `XMOD_PROGRAMS` and `XMOD_EVIDENCE_PROGRAMS`.

Run under `python3 tools/memslot.py --gb 8 --label x --`.

Every run is CPU-bounded through `exec_budget.run_captured`, not a wall
`timeout=`: a wall budget is a claim about the MACHINE, and on 2026-12-31 a
0.12 s image here exceeded a 30 s wall in the full gate (the job's only red
ever, at 614de0a2a2, while passing 50+ gates and 6/6 alone) — a starved child
under load, not a verdict on the compiled image. The CPU bound is the axis
load does not move; see `exec_budget.py`'s header for the measurement.
"""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from exec_budget import COMPILE_TIMEOUT_S, run_captured  # noqa: E402
from test_gimple_runner import (  # noqa: E402
    compile_mojo_to_gimple_exe, find_gcc, run_executable_stdout)

ADD3 = 'def add3(a, b, c):\n    return a + 10 * b + 100 * c\n\n'

PROGRAMS = {
    # The three shapes the parent bug doc names, plus the ones that crashed.
    'print_literal_spread': 'print(*[1, 2, 3])\n',
    'print_literal_spread_sep': 'print(*["a", "b"], sep="-")\n',
    'two_literal_spreads': ADD3 + 'def main():\n    print(add3(*[1], *[2, 3]))\nmain()\n',
    'variable_elements': ADD3 + 'def main():\n    n = 4\n    print(add3(*[n, n + 1, n + 2]))\nmain()\n',
    'one_element_spreads': 'def f(a, b):\n    print(a, b)\nf(*[1.5], *[2.5])\n',
    'literal_into_star_args': 'def f(*rest):\n    print(rest)\nr = f(*[1, 2])\nprint(r)\n',
    'literal_into_kwargs_callee': 'def f(a, b=7, **kw):\n    print(a, b, kw)\nf(*[1, 2])\n',
    'literal_then_positional': 'def f(a, b, c=9):\n    print(a, b, c)\nf(*[1, 2], 3)\n',
    'kwargs_callee_after_expansion': 'def label(name, sep=":", tail=""):\n'
                                     '    print(name + sep + tail)\n'
                                     'label(*["a", "-"], **{"tail": ""})\n',
    'order_preserved': 'def f(*a):\n    print(a)\nf(0, *[1, 2], 3)\n',
    # The callees the AST expansion deliberately SKIPS (instance methods are
    # `MemberExpr`s; constructors keep their splat for the arity binder): the
    # parameter-evidence collectors must read the spread's ELEMENTS, or an
    # unannotated float/bool parameter is typed `int64_t` from the spread node
    # itself and prints `3` / `1 0` where the ordinary spelling prints
    # `4.0` / `True None`. Measured failing before the collectors expanded.
    'method_float_spread': 'class A:\n    def m(self, a, b):\n        print(a + b)\n\n'
                           'def main():\n    o = A()\n    o.m(*[1.5, 2.5])\nmain()\n',
    'method_tagged_spread': 'class A:\n    def m(self, a, b):\n        print(a, b)\n\n'
                            'def main():\n    o = A()\n    o.m(*[True, None])\nmain()\n',
    'self_method_float_spread': 'class A:\n    def m(self, a, b):\n        print(a + b)\n'
                                '    def go(self):\n        self.m(*[1.5, 2.5])\n\n'
                                'def main():\n    A().go()\nmain()\n',
    'ctor_float_spread': 'class C:\n    def __init__(self, a, b):\n        self.a = a\n        self.b = b\n\n'
                         'def main():\n    c = C(*[1.5, 2.5])\n    print(c.a + c.b)\nmain()\n',
    'ctor_tagged_spread': 'class C:\n    def __init__(self, a, b):\n        self.a = a\n        self.b = b\n\n'
                          'def main():\n    c = C(*[True, None])\n    print(c.a, c.b)\nmain()\n',
    # A call inside an f-string interpolation never went through the module
    # rewrite, so its evidence comes only from the collectors.
    'fstring_float_spread': 'def g(a, b):\n    return a + b\n\n'
                            'def main():\n    print(f"{g(*[1.5, 2.5])}")\nmain()\n',
    # An unannotated parameter of a NESTED def takes its type from the float
    # its caller passes (`module_gen._gmi_closure_literal_ctype`). Measured
    # before that fix: `a` and `b` were `int64_t`, so the doubles truncated at
    # the call and the sum printed `3` where CPython prints `4.0`. The spread
    # spelling was wrong the same way; the top-level def was already correct.
    'nested_float_arg': 'def main():\n    def g(a, b):\n        return a + b\n'
                        '    print(g(1.5, 2.5))\nmain()\n',
    'nested_float_spread': 'def main():\n    def g(a, b):\n        return a + b\n'
                           '    print(g(*[1.5, 2.5]))\nmain()\n',
    # The TAGGED-word half of the same root cause: a nested def's parameters
    # are not in `all_functions`, so `callsite_tagged_literal_params` (keyed
    # by bare name) never saw `g(True, None)` and the lifted callee received
    # the raw words — printing `1 0` where CPython prints `True None`. The
    # closure twin (`_gmi_closure_callsite_tagged_params`) records the
    # evidence under the LIFTED name, the body reads it by kind
    # (`_gen_lifted_closure_body`'s reset key), and the call sites box
    # (`_box_lifted_closure_call_args`). The `= None` default sibling pins
    # the omitted-argument pad (the flat `_param_none_defaults` flag).
    'nested_tagged_arg': 'def main():\n    def g(a, b):\n        print(a, b)\n'
                         '    g(True, None)\nmain()\n',
    'nested_tagged_none_default': 'def main():\n    def g(a, b=None):\n'
                                  '        print(a, b)\n'
                                  '    g(True)\nmain()\n',
    # A BUILTIN METHOD callee (`MemberExpr`) is skipped by the AST pass, and
    # its lowerings (`_lower_str_method`, the list/dict/set families) take
    # `node.args` straight to `gen.lower_expr` instead of through
    # `lower_call_args`; `_lower_method_call` is the one entry point they all
    # pass through, and it did not expand the static spread, so the spread
    # NODE reached the method (a raw pointer printed as bytes for `join`, the
    # whole list bound as one element for `append`/`extend`, a SIGSEGV for
    # the dict methods). Measured failing before that expansion (15 of 18
    # probed method shapes differed) and CPython-identical after.
    'method_callee_join': 'print("-".join(*[["a", "b"]]))\n',
    'method_callee_join_variable_element': 'xs = ["a", "b"]\nprint("-".join(*[xs]))\n',
    'method_callee_join_in_fstring': 'print(f"{\'-\'.join(*[[\'a\', \'b\']])}")\n',
    'method_callee_split': 'print("a-b".split(*["-"]))\n',
    'method_callee_replace_two_args': 'print("a-b".replace(*["-", "+"]))\n',
    'method_callee_list_append': 'xs = [1]\nxs.append(*[2])\nprint(xs)\n',
    'method_callee_list_extend': 'xs = [1]\nxs.extend(*[[2, 3]])\nprint(xs)\n',
    'method_callee_dict_get': 'd = {"k": 5}\nprint(d.get(*["k", 0]))\n',
    # A method reached through the CLASS NAME (`A.m(...)`, `_lmc_unbound_class_
    # receiver`) lowers its arguments raw too: the literal was passed as the
    # first parameter (`[1, 2]` where CPython prints `3`).
    'static_method_literal_spread': 'class A:\n    @staticmethod\n    def m(a, b):\n'
                                    '        print(a + b)\n\n'
                                    'def main():\n    A.m(*[1, 2])\nmain()\n',
    'classmethod_literal_spread': 'class A:\n    @classmethod\n    def m(cls, a, b):\n'
                                  '        print(a, b)\n\n'
                                  'def main():\n    A.m(*[1, 2])\nmain()\n',
    # @classmethod called through an INSTANCE (not the class name): the receiver
    # is an instance but `cls` must bind to the CLASS. These three shapes were
    # wrong before the fix in _lower_struct_method_call (printed 2 0 / 0 0).
    'classmethod_inst_ordinary': 'class A:\n    @classmethod\n    def m(cls, a, b):\n'
                                  '        print(a, b)\n\n'
                                  'def main():\n    A().m(1, 2)\nmain()\n',
    'classmethod_via_instance': 'class A:\n    @classmethod\n    def m(cls, a, b):\n'
                                  '        print(a, b)\n\n'
                                  'def main():\n    A().m(*[1, 2])\nmain()\n',
    'classmethod_var_spread': 'class A:\n    @classmethod\n    def m(cls, a, b):\n'
                                  '        print(a, b)\n\n'
                                  'def main():\n    o = A()\n    xs = [1, 2]\n    o.m(*xs)\nmain()\n',
    # Method callees the arm reaches through other entry points, pinned
    # because they already match CPython: a bound method taken into a
    # variable, a `super()` call, a @staticmethod reached through an
    # instance, a `*args` method, a keyword after the spread, and an empty
    # static spread. A regression in any of them is a regression in the
    # method-callee expansion or in the spread the caller hands it.
    'method_bound_var_spread': 'class A:\n    def m(self, a, b):\n        print(a + b)\n\n'
                               'def main():\n    o = A()\n    f = o.m\n    f(*[1, 2])\nmain()\n',
    # The same bound-method-VALUE call through the other two entry shapes:
    # two literal spreads (three pairs for one source argument), and a local
    # branch-joined between a bound method and a plain function (the
    # `_lower_maybe_bound_call` dispatch). Both measured DIFFERENT on master
    # (raw pointer where CPython prints the sum) and pass with the
    # `_lower_bound_method_call_value` / `_lower_maybe_bound_call` expansion.
    'method_bound_var_two_spreads': 'class A:\n    def m(self, a, b, c):\n        print(a + 10 * b + 100 * c)\n\n'
                                    'def main():\n    o = A()\n    f = o.m\n    f(*[1], *[2, 3])\nmain()\n',
    'maybe_bound_method_var_spread': 'class A:\n    def m(self, a, b):\n        return a + b\n\n'
                                     'def g(a, b):\n    return a - b\n\n'
                                     'def main():\n    o = A()\n    c = True\n    if c:\n        f = o.m\n'
                                     '    else:\n        f = g\n    print(f(*[5, 2]))\nmain()\n',
    'method_super_spread': 'class B:\n    def m(self, a, b):\n        print(a * b)\n\n'
                           'class A(B):\n    def go(self):\n        super().m(*[3, 4])\n\n'
                           'def main():\n    A().go()\nmain()\n',
    'method_static_via_instance_spread': 'class A:\n    @staticmethod\n    def m(a, b):\n'
                                         '        print(a + b)\n\n'
                                         'def main():\n    o = A()\n    o.m(*[1, 2])\nmain()\n',
    'method_star_args_spread': 'class A:\n    def m(self, *r):\n        print(r)\n\n'
                               'def main():\n    o = A()\n    o.m(*[1, 2])\nmain()\n',
    'method_kw_after_spread': 'class A:\n    def m(self, a, b=5):\n        print(a, b)\n\n'
                              'def main():\n    o = A()\n    o.m(*[1], b=9)\nmain()\n',
    'empty_static_spread': 'def f(*r):\n    print(len(r))\n\n'
                           'def main():\n    f(*[])\n    f(1, *[])\nmain()\n',
}


def cpython_stdout(src: str) -> tuple:
    py = run_captured([sys.executable, '-c', src])
    return py.returncode, py.stdout


# A struct from ANOTHER module is the shape the module-level AST pass cannot
# resolve: `from xdefn import C` binds a bare name this file never defines, so
# it must stay a splat for `_bind_call_with_star_splat` (the binder that owns
# CPython's arity TypeErrors) instead of being expanded into positional
# arguments. Expanding it raises `gcc -fgimple`'s "too many arguments to
# function 'C___init__'" for a too-many literal, and silently zero-pads a
# too-few one; both are CPython TypeErrors. The runtime-list spelling
# `C(*xs)` already raised correctly, and the two spellings must agree.
XMOD_CTOR = ('class C:\n'
             '    def __init__(self, a, b):\n'
             '        self.a = a\n'
             '        self.b = b\n')

XMOD_PROGRAMS = {
    'imported_ctor_literal_spread': (
        'from xdefn import C\n\ndef main():\n'
        '    c = C(*[3, 4])\n    print(c.a, c.b)\nmain()\n'),
    'imported_ctor_too_many': (
        'from xdefn import C\n\ndef main():\n'
        '    try:\n        C(*[1, 2, 3])\n    except TypeError:\n'
        '        print("too many")\nmain()\n'),
    'imported_ctor_too_few': (
        'from xdefn import C\n\ndef main():\n'
        '    try:\n        C(*[1])\n    except TypeError:\n'
        '        print("too few")\nmain()\n'),
    'qualified_ctor_too_many': (
        'import xdefn\n\ndef main():\n'
        '    try:\n        xdefn.C(*[1, 2, 3])\n    except TypeError:\n'
        '        print("q too many")\nmain()\n'),
    'qualified_ctor_too_few': (
        'import xdefn\n\ndef main():\n'
        '    try:\n        xdefn.C(*[1])\n    except TypeError:\n'
        '        print("q too few")\nmain()\n'),
    # An imported constructor's parameters/fields take their types from the
    # cross-module literal hints, which must also read a static spread's
    # elements (the ordinary spellings were already correct).
    'imported_ctor_float_spread': (
        'from xdefn import C\n\ndef main():\n'
        '    c = C(*[1.5, 2.5])\n    print(c.a + c.b)\nmain()\n'),
    'imported_ctor_tagged_spread': (
        'from xdefn import C\n\ndef main():\n'
        '    c = C(*[True, None])\n    print(c.a, c.b)\nmain()\n'),
}

XMOD_COLLISION_DEFN = (
    'class A:\n    def m(self, a, b):\n        return a + b\n\n'
    'class B:\n    @classmethod\n    def cm(cls, a, b):\n        return a + b\n')
XMOD_COLLISION_USE = (
    'class A:\n    def m(self, a, b):\n        return a + b\n\n'
    'from xdefn import B\n\n'
    'def main():\n    o = A()\n    print(o.m(1.5, 2.5))\n'
    '    b = B()\n    print(b.cm(0.5, 0.5))\nmain()\n')

# Call-site parameter evidence has to see the ELEMENTS of a static spread too,
# in an imported callee: `g(*[True, None])` must reach an unannotated
# parameter as the tagged word (otherwise `str()` prints 1/0), and
# `rev(*["abc"])` must ground `seq` as a str rather than the use-derived
# `MojoList *` (otherwise the str's own bytes are iterated as a list and
# printed as decimal addresses).
XMOD_EVIDENCE_DEFN = (
    'def show(a, b):\n    print(a, b)\n\n'
    'def rev(seq):\n    out = []\n    for c in reversed(seq):\n'
    '        out.append(c)\n    print(out)\n')
XMOD_EVIDENCE_PROGRAMS = {
    'imported_tagged_literals': (
        'from xdefn import show\n\ndef main():\n'
        '    show(*[True, None])\nmain()\n'),
    'imported_str_element_evidence': (
        'from xdefn import rev\n\ndef main():\n'
        '    rev(*["abc"])\nmain()\n'),
}

# A float argument reaches an imported callee's unannotated parameter as a `double`
# when every call in the closure passes a float (`cross_module.closure_number_slots`).
# Without it, `g(1.5, 2.5)` truncates to int64 (`3`). The static-spread spelling must
# agree with the ordinary one. One int, str or None caller and the parameter stays a
# word: the `mixed` rows printed a box address when agreeing float LITERALS were taken
# for proof. Kept apart from XMOD_EVIDENCE_DEFN, whose tagged-literal program is a
# separate, already-tracked failure.
XMOD_FLOAT_DEFN = ('def g(a, b):\n    return a + b\n\n'
                   'def show(a):\n    print(a)\n\n'
                   'class A:\n    def m(self, a, b):\n        return a + b\n')
XMOD_FLOAT_PROGRAMS = {
    'imported_float_literals': (
        'from xdefn import g\n\ndef main():\n'
        '    print(g(1.5, 2.5))\nmain()\n'),
    'imported_float_spread': (
        'from xdefn import g\n\ndef main():\n'
        '    print(g(*[1.5, 2.5]))\nmain()\n'),
    'imported_method_float_literals': (
        'from xdefn import A\n\ndef main():\n'
        '    o = A()\n    print(o.m(1.5, 2.5))\nmain()\n'),
    'imported_method_float_spread': (
        'from xdefn import A\n\ndef main():\n'
        '    o = A()\n    print(o.m(*[1.5, 2.5]))\nmain()\n'),
    'imported_float_variable': (
        'from xdefn import g\n\ndef main():\n    x = 1.5\n'
        '    print(g(x, x))\nmain()\n'),
    'mixed_float_and_int': (
        'from xdefn import g\n\ndef main():\n    n = 3\n'
        '    print(g(1.5, 2.5))\n    print(g(n, n))\n    print(g(3, 4))\nmain()\n'),
    'mixed_float_str_none': (
        'from xdefn import show\n\ndef main():\n    s = "ab" + str(1)\n'
        '    show(1.5)\n    show(s)\n    show(None)\nmain()\n'),
}


# A method reached through the CLASS NAME (`A.m(...)`) is an `IdentExpr`
# receiver naming a struct. The parameter-evidence collectors must resolve it
# to that struct, or the callee's unannotated parameters never see the call's
# argument types: `A.m(1.5, 2.5)` then prints `3` (both params typed int64_t)
# where CPython prints `4.0`. A static spread through the class name must also
# contribute its ELEMENTS as the evidence, not the spread node.
#
# TAGGED literals through the class name (`A.m(True, None)`, `A.m(*[True, None])`)
# are pinned too: the callee's tagged-word evidence must see a static spread's
# elements, and the class-name call must box its tagged arguments by kind the
# way the instance call does (both were missing; `1 0` before).
CLASS_NAME_EVIDENCE_PROGRAMS = {
    'static_float_args': 'class A:\n    @staticmethod\n    def m(a, b):\n'
                         '        print(a + b)\n\n'
                         'def main():\n    A.m(1.5, 2.5)\nmain()\n',
    'classmethod_float_args': 'class A:\n    @classmethod\n    def m(cls, a, b):\n'
                              '        print(a + b)\n\n'
                              'def main():\n    A.m(1.5, 2.5)\nmain()\n',
    'classmethod_float_spread': 'class A:\n    @classmethod\n    def m(cls, a, b):\n'
                                '        print(a + b)\n\n'
                                'def main():\n    A.m(*[1.5, 2.5])\nmain()\n',
    'classmethod_tagged_plain': 'class A:\n    @classmethod\n    def m(cls, a, b):\n'
                                '        print(a, b)\n\n'
                                'def main():\n    A.m(True, None)\nmain()\n',
    'classmethod_tagged_spread': 'class A:\n    @classmethod\n    def m(cls, a, b):\n'
                                 '        print(a, b)\n\n'
                                 'def main():\n    A.m(*[True, None])\nmain()\n',
}


def compile_two_files(defn: str, use_src: str) -> str:
    """Compile `use_src` (which imports `xdefn`) with the sibling `xdefn`
    inlined, build it with gcc -fgimple, and return its stdout."""
    from gimple_codegen import compile_to_gimple
    with tempfile.TemporaryDirectory() as wd:
        open(os.path.join(wd, 'xdefn.py'), 'w').write(defn)
        entry = os.path.join(wd, 'xdefn_use.py')
        open(entry, 'w').write(use_src)
        c_code = compile_to_gimple(use_src, do_imports=True, filename=entry)
    with tempfile.NamedTemporaryFile(mode='w', suffix='.c', delete=False) as f:
        f.write(c_code)
        c_file = f.name
    exe = c_file.replace('.c', '.exe')
    try:
        gcc = subprocess.run(
            [find_gcc(), '-fgimple', '-I' + os.path.join(ROOT, 'runtime'),
             '-o', exe, c_file, os.path.join(ROOT, 'runtime', 'fire_runtime.c')],
            capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if gcc.returncode != 0:
            raise AssertionError('gcc -fgimple rejected the generated C:\n'
                                 + gcc.stderr[:2000])
        return run_executable_stdout(exe)
    finally:
        for p in (c_file, exe):
            try:
                os.unlink(p)
            except OSError:
                pass


def cpython_two_files(defn: str, use_src: str) -> tuple:
    with tempfile.TemporaryDirectory() as wd:
        open(os.path.join(wd, 'xdefn.py'), 'w').write(defn)
        entry = os.path.join(wd, 'xdefn_use.py')
        open(entry, 'w').write(use_src)
        py = run_captured([sys.executable, entry], cwd=wd)
        return py.returncode, py.stdout


class StaticStarSpreadIsPositional(unittest.TestCase):
    def test_each_program_matches_cpython(self):
        for name, src in PROGRAMS.items():
            with self.subTest(name=name):
                ref_rc, ref_out = cpython_stdout(src)
                exe = compile_mojo_to_gimple_exe(src)
                r = run_captured([exe])
                # A mis-bound slot can print raw bytes; decode leniently so
                # that fails as a mismatch, not as a decode error.
                self.assertEqual(r.returncode, ref_rc,
                                 '%s: exit %d, stderr=%r' % (name, r.returncode, r.stderr[-800:]))
                self.assertEqual(r.stdout, ref_out, '%s: stdout' % name)

    def test_imported_constructor_spread_is_bound_by_the_binder(self):
        for name, use_src in XMOD_PROGRAMS.items():
            with self.subTest(name=name):
                ref_rc, ref_out = cpython_two_files(XMOD_CTOR, use_src)
                out = compile_two_files(XMOD_CTOR, use_src)
                self.assertEqual(ref_rc, 0, '%s: CPython oracle failed' % name)
                self.assertEqual(out, ref_out, '%s: stdout' % name)

    def test_class_name_call_gets_param_evidence(self):
        for name, src in CLASS_NAME_EVIDENCE_PROGRAMS.items():
            with self.subTest(name=name):
                ref_rc, ref_out = cpython_stdout(src)
                exe = compile_mojo_to_gimple_exe(src)
                r = run_captured([exe])
                self.assertEqual(r.returncode, ref_rc,
                                 '%s: exit %d, stderr=%r' % (name, r.returncode, r.stderr[-800:]))
                self.assertEqual(r.stdout, ref_out, '%s: stdout' % name)

    def test_imported_callee_gets_spread_element_evidence(self):
        for name, use_src in XMOD_EVIDENCE_PROGRAMS.items():
            with self.subTest(name=name):
                ref_rc, ref_out = cpython_two_files(XMOD_EVIDENCE_DEFN, use_src)
                out = compile_two_files(XMOD_EVIDENCE_DEFN, use_src)
                self.assertEqual(ref_rc, 0, '%s: CPython oracle failed' % name)
                self.assertEqual(out, ref_out, '%s: stdout' % name)

    def test_local_class_import_collision_matches_cpython_in_a_fresh_process(self):
        # A local class whose bare name collides with a class an imported
        # module defines is renamed by the collision pass (`xdefn_use_A`);
        # the imported winner keeps `A`. Process-state sensitive: a prior
        # compile of the same module in this process changes the shared
        # registered-struct state and hides the failure, so compile the
        # single case in a fresh interpreter.
        ref_rc, ref_out = cpython_two_files(
            XMOD_COLLISION_DEFN, XMOD_COLLISION_USE)
        self.assertEqual(ref_rc, 0, 'CPython oracle failed')
        script = (
            'import sys\n'
            'sys.path.insert(0, %r)\n'
            'import test_gir_spread_static_literal_args as t\n'
            'sys.stdout.write(t.compile_two_files(t.XMOD_COLLISION_DEFN, '
            't.XMOD_COLLISION_USE))\n' % ROOT)
        r = subprocess.run([sys.executable, '-c', script],
                           capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        self.assertEqual(r.returncode, 0,
                         'fresh-process compile failed: %s' % r.stderr[-2000:])
        self.assertEqual(r.stdout, ref_out,
                         'local class/import collision stdout')

    def test_run_sites_are_cpu_bounded_not_wall(self):
        # The root cause of gate-gir-static-star-spread-is-positional: a
        # wall timeout on a compiled image is a claim about the machine,
        # not the program (a 0.12 s image hit a 30 s wall in the full gate
        # at 614de0a2a2 under load, while passing alone). Runs must go
        # through exec_budget.run_captured (CPU-bounded); only the
        # compile/link sites may carry a wall timeout, and they must name
        # COMPILE_TIMEOUT_S rather than a raw literal.
        with open(__file__) as f:
            src = f.read()
        # No raw numeric wall-timeout on any subprocess.run call.
        self.assertNotRegex(src, r'subprocess\.run\([^)]*timeout=\d')
        # Run sites use the CPU-bounded helper.
        self.assertIn('run_captured(', src)
        # Compile budgets are named, not raw literals.
        self.assertIn('timeout=COMPILE_TIMEOUT_S', src)

    def test_imported_callee_gets_float_literal_evidence(self):
        for name, use_src in XMOD_FLOAT_PROGRAMS.items():
            with self.subTest(name=name):
                ref_rc, ref_out = cpython_two_files(XMOD_FLOAT_DEFN, use_src)
                out = compile_two_files(XMOD_FLOAT_DEFN, use_src)
                self.assertEqual(ref_rc, 0, '%s: CPython oracle failed' % name)
                self.assertEqual(out, ref_out, '%s: stdout' % name)


if __name__ == '__main__':
    unittest.main(verbosity=2)
