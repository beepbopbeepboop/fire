#!/usr/bin/env python3
"""CPython's argument-binding TypeError for method and constructor calls.

A call whose arguments the callee cannot bind must raise a catchable TypeError
(so the program's `except TypeError` arm runs), and must never silently pad a
missing parameter or drop a keyword. Every shape in PROGRAMS is compiled with
the reference GIMPLE backend and run; stdout must equal CPython's on the same
text.

The uncaught-message pins compare the runtime's first stderr line
(`Unhandled exception: TypeError: <text>`) against CPython's own text for the
same program, so the expected wording is the oracle's, not a hand-typed copy.

Shapes:
  B1 `o.m(1, 2, 3)`      method, too many
  B2 `o.m(*[1, 2, 3])`   method, too many, static spread
  B3 `C(1, 2, 3)`        constructor, too many
  B6 `o.m(1)`            method, too few
  B7 `C(1)`              constructor, too few
  B4/B5/B8 are controls: a constructor splat (owned by the splat binder),
  a free function's surplus, and a free function's too-few call.

The K family is the constructor's KEYWORD calls, against a THREE-parameter
`K.__init__(self, a, b, c)`, plus the free function's duplicate `f(1, 2, b=3)`
against a two-parameter `f(a, b)`. A keyword that names a parameter the
positional arguments already bound must raise "got multiple values", not bind
silently (free function) nor report a missing parameter (constructor).

The controls pin that a keyword call that DOES bind still binds (all-keyword,
mixed, a defaulted parameter, and a `**kwargs` constructor).

The M family is the METHOD keyword shapes, against `A.m(self, a, b)`: a
keyword duplicating a positional slot (M1) must raise "got multiple values"
rather than drop the keyword and bind; an unexpected keyword (M2) and a
missing required parameter (M3) must raise CPython's text. The two
`method_kw_*_control` programs pin that the keyword calls that do bind keep
binding.
"""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from test_gimple_runner import compile_mojo_to_gimple_exe  # noqa: E402

_CLASSES = (
    'class C:\n'
    '    def __init__(self, a, b):\n'
    '        self.a = a\n'
    '        self.b = b\n\n'
    'class A:\n'
    '    def m(self, a, b):\n'
    '        print(a, b)\n\n'
    'def f(a, b):\n'
    '    print(a, b)\n\n'
)


def _program(call: str) -> str:
    return (_CLASSES + 'def main():\n    try:\n        ' + call +
            '\n    except TypeError:\n        print("caught")\nmain()\n')


# The K family's own class: a THREE-parameter constructor (the shared `C` has
# two, too few for a keyword that skips a middle slot).
_KW_CLASSES = (
    'class K:\n'
    '    def __init__(self, a, b, c):\n'
    '        self.a = a\n'
    '        self.b = b\n'
    '        self.c = c\n\n'
)


def _kw_program(call: str) -> str:
    return (_KW_CLASSES + 'def main():\n    try:\n        ' + call +
            '\n    except TypeError:\n        print("caught")\nmain()\n')


PROGRAMS = {
    'B1_method_too_many': _program('A().m(1, 2, 3)'),
    'B2_method_too_many_spread': _program('A().m(*[1, 2, 3])'),
    'B3_ctor_too_many': _program('C(1, 2, 3)'),
    'B6_method_too_few': _program('A().m(1)'),
    'B7_ctor_too_few': _program('C(1)'),
    'B4_ctor_splat_too_many_control': _program('C(*[1, 2, 3])'),
    'B5_free_too_many_control': _program('f(1, 2, 3)'),
    'B8_free_too_few_control': _program('f(1)'),
    'ctor_exact_arity_control': (_CLASSES + 'def main():\n'
                                 '    c = C(3, 4)\n    print(c.a + c.b)\nmain()\n'),
    'K1_ctor_kw_missing_trailing': _kw_program('K(1, b=2)'),
    'K2_ctor_kw_missing_two': _kw_program('K(b=2)'),
    'K3_ctor_kw_missing_mid': _kw_program('K(1, c=3)'),
    'K11_ctor_kw_duplicate_slot': _kw_program('K(1, 2, b=3)'),
    'K12_ctor_kw_unexpected': _kw_program('K(1, 2, z=3)'),
    'K16_free_kw_duplicate_control': _program('f(1, 2, b=3)'),
    # Method keyword shapes (M1/M2/M3 from the bug)
    'M1_method_kw_duplicate_slot': _program('A().m(1, 2, b=3)'),
    'M2_method_kw_unexpected': _program('A().m(1, z=2)'),
    'M3_method_kw_missing_required': _program('A().m(a=1)'),
    # Controls: keyword calls that DO bind must keep binding.
    'method_kw_mixed_control': _program('A().m(1, b=2)'),
    'method_kw_all_control': _program('A().m(a=1, b=2)'),
    # Controls: keyword calls that DO bind must keep binding, with the
    # keyword's value flowing into the field.
    'ctor_kw_exact_control': (_KW_CLASSES + 'def main():\n'
                              '    k = K(3, b=4, c=5)\n'
                              '    print(k.a + k.b + k.c)\nmain()\n'),
    'ctor_kw_mixed_control': (_KW_CLASSES + 'def main():\n'
                              '    k = K(1, b=2, c=3)\n'
                              '    print(k.a + k.b + k.c)\nmain()\n'),
    'ctor_dstar_kw_control': (
        'class E:\n'
        '    def __init__(self, a, **kw):\n'
        '        self.a = a\n\n'
        'def main():\n'
        '    e = E(1, z=9)\n    print(e.a)\nmain()\n'),
}


# Shapes whose UNCAUGHT text is pinned. Each runs to an unhandled TypeError.
_DEFAULTS_CLASSES = (
    'class D:\n'
    '    def __init__(self, a, b=2):\n'
    '        self.a = a\n'
    '        self.b = b\n\n'
)

UNCAUGHT_SHAPES = {
    'ctor_missing_one': _CLASSES + 'def main():\n    C(1)\nmain()\n',
    'ctor_missing_two': _CLASSES + 'def main():\n    C()\nmain()\n',
    'ctor_too_many_control': _CLASSES + 'def main():\n    C(1, 2, 3)\nmain()\n',
    'defaulted_ctor_missing_one': _DEFAULTS_CLASSES + 'def main():\n    D()\nmain()\n',
    'ctor_kw_missing_trailing': _KW_CLASSES + 'def main():\n    K(1, b=2)\nmain()\n',
    'ctor_kw_missing_mid': _KW_CLASSES + 'def main():\n    K(1, c=3)\nmain()\n',
    'ctor_kw_duplicate_slot': _KW_CLASSES + 'def main():\n    K(1, 2, b=3)\nmain()\n',
    'ctor_kw_unexpected': _KW_CLASSES + 'def main():\n    K(1, 2, z=3)\nmain()\n',
    'free_kw_duplicate_control': _CLASSES + 'def main():\n    f(1, 2, b=3)\nmain()\n',
    # Method keyword uncaught shapes
    'method_kw_unexpected': _CLASSES + 'def main():\n    A().m(1, z=2)\nmain()\n',
    'method_kw_missing_required': _CLASSES + 'def main():\n    A().m(a=1)\nmain()\n',
}


def cpython_run(src: str) -> tuple:
    py = subprocess.run([sys.executable, '-c', src], capture_output=True,
                        text=True, timeout=60)
    return py.returncode, py.stdout, py.stderr


def cpython_uncaught_text(src: str) -> str:
    """The `TypeError: ...` line CPython prints for an uncaught exception."""
    rc, _out, err = cpython_run(src)
    assert rc == 1, 'CPython oracle did not raise: rc=%d' % rc
    return err.strip().splitlines()[-1].split(': ', 1)[1]


class CtorMethodArityBinding(unittest.TestCase):
    def test_each_shape_matches_cpython(self):
        for name, src in PROGRAMS.items():
            with self.subTest(name=name):
                ref_rc, ref_out, _ = cpython_run(src)
                self.assertEqual(ref_rc, 0, '%s: CPython oracle failed' % name)
                exe = compile_mojo_to_gimple_exe(src)
                r = subprocess.run([exe], capture_output=True, text=True,
                                   timeout=30)
                self.assertEqual(r.returncode, 0, '%s: exit code' % name)
                self.assertEqual(r.stdout, ref_out, '%s: stdout' % name)

    def test_uncaught_message_matches_cpython(self):
        for name, src in UNCAUGHT_SHAPES.items():
            with self.subTest(name=name):
                expected = 'Unhandled exception: TypeError: ' + \
                    cpython_uncaught_text(src)
                exe = compile_mojo_to_gimple_exe(src)
                r = subprocess.run([exe], capture_output=True, text=True,
                                   timeout=30)
                self.assertEqual(r.returncode, 1, '%s: exit code' % name)
                _lines = r.stderr.splitlines()
                self.assertEqual(_lines[0] if _lines else '', expected,
                                 '%s: uncaught message' % name)

    def test_defaulted_param_binds_and_is_not_named_missing(self):
        # One argument against `def __init__(self, a, b=2)`: `b`'s default
        # binds, so the call succeeds -- a required-set built without the
        # defaults record would have named `b` missing here.
        src = (_DEFAULTS_CLASSES +
               'def main():\n    d = D(1)\n    print(d.a + d.b)\nmain()\n')
        ref_rc, ref_out, _ = cpython_run(src)
        self.assertEqual(ref_rc, 0, 'CPython oracle failed')
        exe = compile_mojo_to_gimple_exe(src)
        r = subprocess.run([exe], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, 'exit code')
        self.assertEqual(r.stdout, ref_out, 'stdout')


if __name__ == '__main__':
    unittest.main(verbosity=2)
