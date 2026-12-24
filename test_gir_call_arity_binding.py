#!/usr/bin/env python3
"""CPython's argument-binding TypeError at a method or constructor call.

A call whose arity is a compile-time fact must raise the same TypeError
CPython raises, so that `except TypeError` catches it. Before the fix an
ordinary constructor call `C(1, 2, 3)` against `__init__(self, a, b)` reached
gcc as a too-many-arguments call (a compile error), and `C(1)` was silently
zero-padded and constructed. Free functions and the splat spellings already
raised correctly; this file pins the ordinary constructor shapes, the method
shapes that are the same judgement, and the valid calls that must NOT raise.

Each program wraps the call in `try: ... except TypeError: print("caught")`,
is compiled with the reference GIMPLE backend and run; stdout and exit code
must equal CPython's on the same text.

Run under `python3 tools/memslot.py --gb 8 --label x --`.
"""
import os
import re
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from test_gimple_runner import compile_mojo_to_gimple_exe  # noqa: E402

A = ('class A:\n'
     '    def m(self, a, b):\n'
     '        print(a, b)\n'
     '    def n(self, a, b=2):\n'
     '        print(a, b)\n\n')
C = ('class C:\n'
     '    def __init__(self, a, b):\n'
     '        self.a = a\n'
     '        self.b = b\n\n')
D = ('class D:\n'
     '    def __init__(self, a, b=1, *, k):\n'
     '        print(a, b, k)\n\n')
E = ('class E:\n'
     '    def __init__(self, a, b=2):\n'
     '        print(a, b)\n\n')
K = ('class K:\n'
     '    def __init__(self, a, **kw):\n'
     '        print(a, len(kw))\n\n')
F = 'def f(a, b):\n    print(a, b)\n\n'
V = ('class V:\n'
     '    def __init__(self, *args):\n'
     '        print(len(args))\n\n')
W = ('class W:\n'
     '    def __init__(self, *args):\n'
     '        print(args)\n\n')
M = ('class M:\n'
     '    def m(self, *args):\n'
     '        print(args)\n\n')


def prog(defs, body):
    """`defs` followed by `main` running `body` inside the caught-TypeError try."""
    lines = ''.join('        ' + ln + '\n' for ln in body)
    return (defs + 'def main():\n    try:\n' + lines
            + '    except TypeError:\n        print("caught")\nmain()\n')


PROGRAMS = {
    # B1/B2: method, too many, ordinary and static spread.
    'B1_method_too_many': prog(A, ['o = A()', 'o.m(1, 2, 3)']),
    'B2_method_too_many_spread': prog(A, ['o = A()', 'o.m(*[1, 2, 3])']),
    # B3: constructor, too many, ordinary spelling.
    'B3_ctor_too_many': prog(C, ['c = C(1, 2, 3)']),
    # B4 control: constructor, too many, splat spelling (the splat binder's).
    'B4_ctor_too_many_splat': prog(C, ['c = C(*[1, 2, 3])']),
    # B5 control: free function, too many.
    'B5_free_too_many': prog(F, ['f(1, 2, 3)']),
    # B6: method, too few, silently zero-padded before the fix.
    'B6_method_too_few': prog(A, ['o = A()', 'o.m(1)']),
    # B7: constructor, too few, silently constructed before the fix.
    'B7_ctor_too_few': prog(C, ['c = C(1)']),
    # B8 control: free function, too few.
    'B8_free_too_few': prog(F, ['f(1)']),
    # The same constructor shapes in every position a value is consumed.
    'ctor_too_few_assigned': prog(C, ['x = C(1)']),
    'ctor_too_many_bare_statement': prog(C, ['C(1, 2, 3)']),
    'ctor_too_few_bare_statement': prog(C, ['C(1)']),
    'ctor_too_few_as_argument': prog(C, ['print(C(1).a)']),
    # Missing keyword-only parameter of a constructor.
    'ctor_kwonly_missing': prog(D, ['d = D(1)']),
    # Constructor keyword the signature does not accept.
    'ctor_unexpected_keyword': prog(C, ['c = C(1, 2, z=3)']),
    # No arguments at all against two required parameters.
    'ctor_no_args': prog(C, ['c = C()']),
    # Valid calls that must NOT raise: defaults, keywords, `**kwargs`, `*args`.
    'ctor_default_used': prog(E, ['E(1)']),
    'ctor_keyword_binds': prog(C, ['c = C(b=2, a=1)', 'print(c.a, c.b)']),
    'ctor_kwonly_given': prog(D, ['D(1, k=3)']),
    'ctor_kwargs_accepts_any_keyword': prog(K, ['K(1, z=2, y=3)']),
    'method_default_used': prog(A, ['o = A()', 'o.n(1)']),
    # Method keyword the signature does not accept (CPython: TypeError). The
    # keyword used to be dropped and the call ran, printing `1 2`.
    'method_unexpected_keyword': prog(A, ['o = A()', 'o.m(1, 2, z=3)']),
    'method_unexpected_keyword_defaulted': prog(A, ['o = A()', 'o.n(1, c=3)']),
    # Valid keyword spellings of a method must still bind by name.
    'method_keyword_binds': prog(A, ['o = A()', 'o.m(b=2, a=1)']),
    'method_keyword_with_default': prog(A, ['o = A()', 'o.n(1, b=5)']),
    # `*args` constructor: every trailing positional must reach the pack, not
    # just the first (compiled printed `1` for `V(1, 2, 3)`).
    'ctor_varargs_all_positionals': prog(V, ['V(1, 2, 3)']),
    'ctor_varargs_one_positional': prog(V, ['V(7)']),
    'ctor_varargs_no_positional': prog(V, ['V()']),
    # The pack's ELEMENT VALUES, not just its count: the ctor packer kept its
    # own hand-rolled element boxing, so str/bool elements went in through the
    # int accessor — `W("a", "b")` printed the pointers' decimal addresses and
    # `W(True)` printed `1` where CPython prints `('a', 'b')` / `(True,)`.
    # (The free-function packer has been right about these since
    # `_append_vararg_element`; the mixed case pins both together.)
    'ctor_varargs_str_elements': prog(W, ['W("a", "b")']),
    'ctor_varargs_bool_literal': prog(W, ['W(True)']),
    'ctor_varargs_mixed_elements': prog(W, ['W("a", 1, None, True, 2.5)']),
    # A bool VARIABLE packed into `*args` (not a literal): the appender only
    # consulted the AST node, so `b` went in as a bare int word and printed
    # `(1,)`. Both packing paths share `_append_vararg_element`.
    'free_varargs_bool_var': prog(
        'def f(*args):\n    print(args)\n\n',
        ['b = True', 'f(b)']),
    'ctor_varargs_bool_var': prog(W, ['b = True', 'W(b)']),
    'free_varargs_bool_var_false': prog(
        'def f(*args):\n    print(args)\n\n',
        ['b = False', 'f(b)']),
    'free_varargs_bool_var_read_back': prog(
        'def f(*args):\n    print(args[0], args[0] + 1)\n\n',
        ['b = True', 'f(b)']),
    # A float32 element in a `*args` pack: the shared appender had no float
    # arm, so `1.5` went into the int64 slot as 1 (CPython: `(1.5,)`). The
    # variable and the literal spellings, free function and method, plus the
    # constructor pack, all go through `_append_vararg_element`.
    'free_varargs_float32_var': prog(
        'def f(*args):\n    print(args)\n\n',
        ['var x = Scalar[DType.float32](1.5)', 'f(x)']),
    'free_varargs_float32_literal': prog(
        'def f(*args):\n    print(args)\n\n',
        ['f(Scalar[DType.float32](1.5))']),
    'method_varargs_float32_var': prog(
        M, ['o = M()', 'var x = Scalar[DType.float32](1.5)', 'o.m(x)']),
    'ctor_varargs_float32_var': prog(
        W, ['var x = Scalar[DType.float32](1.5)', 'W(x)']),
    # The BARE `x = Scalar[DType.float32](...)` spelling: the pre-pass hinted
    # the local `int64_t` and the store truncated it, so the pack, the print
    # and the arithmetic all saw `1` where `var` gives `1.5`. Every reader of
    # the local must see the float, not just the `*args` packer.
    'free_varargs_float32_bare': prog(
        'def f(*args):\n    print(args)\n\n',
        ['x = Scalar[DType.float32](1.5)', 'f(x)']),
    'float32_bare_print': prog(
        '', ['x = Scalar[DType.float32](1.5)', 'print(x)']),
    'float32_bare_arithmetic': prog(
        '', ['x = Scalar[DType.float32](1.5)', 'print(x + 1.0)']),
}


# CPython has no Mojo `Scalar`/`DType`; the oracle run gets this shim in front
# of the program (the compiled run does not — it is Mojo source). It maps
# `Scalar[DType.float32](x)` to `float(x)`, which is exact for the literals
# used here, so CPython's `(1.5,)` is the reference answer.
CPYTHON_SHIM = ('class DType:\n'
                '    float32 = "float32"\n'
                'class Scalar:\n'
                '    def __class_getitem__(cls, dtype):\n'
                '        return float\n')


def cpython_stdout(src: str) -> tuple:
    # Mojo's `var x = ...` declaration is a plain assignment in Python.
    py_src = re.sub(r'^(\s*)var ', r'\1', src, flags=re.M)
    py = subprocess.run([sys.executable, '-c', CPYTHON_SHIM + py_src],
                        capture_output=True, text=True, timeout=60)
    return py.returncode, py.stdout


class CallArityBinding(unittest.TestCase):
    def test_each_program_matches_cpython(self):
        for name, src in PROGRAMS.items():
            with self.subTest(name=name):
                ref_rc, ref_out = cpython_stdout(src)
                exe = compile_mojo_to_gimple_exe(src)
                r = subprocess.run([exe], capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, ref_rc,
                                 '%s: exit %d, stderr=%r' % (name, r.returncode, r.stderr[-800:]))
                self.assertEqual(r.stdout, ref_out, '%s: stdout' % name)


if __name__ == '__main__':
    unittest.main()
