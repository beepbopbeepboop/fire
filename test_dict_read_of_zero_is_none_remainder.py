"""Regression test: a dict read of a stored 0 is not None in the four
remainder shapes (compiled path).

The 2026-12-29 fix (doc bugs/mid/CODEGEN_dict_read_of_zero_is_none_remainder.md,
deleted with it) left four shapes open where `_lbt_boxed_none_compare`'s union
arm asked "None box OR word 0" of a `.get`-bound word and a STORED 0 answered
the `== 0` half as None, each measured with a dict {'a': 0}:

1. unknown value domain -- an unannotated dict attribute read through an
   untyped parameter (`v = g.u.get('a'); v is None` answered True);
2. field -- `self.<f> = <boxed dict read>` and the bare-receiver
   `o.m = d.get(k)` store (the field tested as None; a miss printed an
   address instead of None);
3. module global -- a toplevel `top = M.get('a')` tested inside a function;
4. `x: int` parameter -- `x is None` folded to False even when a call site
   passed a missing read (CPython still answers True).

Plus the doc's separate defect: a dict literal in a CLASS BODY was
initialized EMPTY (`C.d: dict[str, int] = {'a': 0, 'b': 2}` printed
`len(C.d) == 0` and raised KeyError on `C.d['b']`).

Each source below is the ratchet case's shape, run whole-program in LINK mode
(`program_stdout_linked`, the way `fire.py build` builds). Expected outputs
are CPython's, measured with python3 on the same text. Without the fix each
test fails on its first line: shapes 1-3 print `True`/`None` where CPython
prints `False`/`0`, shape 4 folds to `False False False False`, and the
class-attr case exits non-zero on the KeyError (so `_check` reports the
compiled program's exit).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_gimple import program_stdout_linked  # noqa: E402

# 1. Unknown value domain: an unannotated dict attribute, read through an
#    untyped parameter -- the self-built compiler's own shape.
UNKNOWN_DOMAIN_SRC = (
    'class Gen:\n'
    '    def __init__(self):\n'
    '        self.u = {}\n'
    "        self.u['a'] = 0\n"
    '\n'
    '    def check(self, g):\n'
    "        v = g.u.get('a')\n"
    '        return v is None\n'
    '\n'
    '    def show(self, g):\n'
    "        print(g.u.get('a'), g.u.get('z'))\n"
    '\n'
    '\n'
    'def unknown_domain():\n'
    '    g = Gen()\n'
    '    print(g.check(g))\n'
    '    g.show(g)\n'
    '\n'
    '\n'
    'unknown_domain()\n'
)

# 2. Field: a dict read stored into a field, then the field tested -- both
#    the `self.<f> = ...` store and the bare-receiver one, hit and miss.
FIELD_SRC = (
    'class G2:\n'
    '    def __init__(self):\n'
    "        self.d = {'a': 0}\n"
    '\n'
    '    def store_in(self):\n'
    '        self.slot = self.d.get(\'a\')\n'
    '\n'
    '    def check_slot(self):\n'
    '        return self.slot is None\n'
    '\n'
    '\n'
    'def field_read():\n'
    '    g = G2()\n'
    '    g.store_in()\n'
    '    print(g.check_slot(), g.slot is None, g.slot)\n'
    '    h = G2()\n'
    "    h.d = {'a': 0}\n"
    "    h.slot = h.d.get('a')\n"
    '    print(h.slot is None, h.slot)\n'
    '    h2 = G2()\n'
    "    h2.d = {'a': 0}\n"
    "    h2.slot = h2.d.get('z')\n"
    '    print(h2.slot is None, h2.slot)\n'
    '\n'
    '\n'
    'field_read()\n'
)

# 3. Module global: a toplevel dict read, tested inside a function.
MODULE_GLOBAL_SRC = (
    "M2 = {'a': 0}\n"
    'top2 = M2.get(\'a\')\n'
    '\n'
    '\n'
    'def use_top2():\n'
    '    return top2 is None\n'
    '\n'
    '\n'
    'def show_top2():\n'
    '    print(top2)\n'
    '\n'
    '\n'
    'def module_global():\n'
    '    print(use_top2(), top2 is None)\n'
    '    show_top2()\n'
    '\n'
    '\n'
    'module_global()\n'
)

# 4. An `x: int` parameter handed a missing read: the annotation is wrong in
#    the source, but CPython still answers True.
INT_PARAM_SRC = (
    'def take_int(x: int):\n'
    '    return x is None\n'
    '\n'
    '\n'
    'def int_param():\n'
    "    d = {'a': 0}\n"
    "    print(take_int(d.get('z')), take_int(d.get('a')), take_int(5),\n"
    '          take_int(None))\n'
    '\n'
    '\n'
    'int_param()\n'
)

# The class-body dict literal: empty at run time before the fix, so
# `C2.d['b']` raised KeyError and the program exited non-zero.
CLASSATTR_DICT_SRC = (
    'class C2:\n'
    "    d: dict[str, int] = {'a': 0, 'b': 2}\n"
    '\n'
    '\n'
    'class E2:\n'
    "    e = {'n': None, 's': 'x', 'f': 1.5, 't': True}\n"
    '\n'
    '\n'
    'def classattr_dict():\n'
    '    print(len(C2.d), C2.d[\'b\'], C2.d[\'a\'], C2.d.get(\'z\') is None,\n'
    "          C2.d.get('a') is None)\n"
    '    print(len(E2.e), E2.e[\'n\'], E2.e[\'s\'], E2.e[\'f\'], E2.e[\'t\'],\n'
    "          E2.e['n'] is None, E2.e.get('z') is None)\n"
    '\n'
    '\n'
    'classattr_dict()\n'
)


def _check(src, want):
    got, _c_src, err = program_stdout_linked(src)
    assert not err, err
    assert got == want, f'{got!r} != {want!r}'


def test_unknown_domain_get_of_zero_is_not_none():
    _check(UNKNOWN_DOMAIN_SRC, 'False\n0 None\n')


def test_field_get_of_zero_is_not_none():
    _check(FIELD_SRC, 'False False 0\nFalse 0\nTrue None\n')


def test_module_global_get_of_zero_is_not_none():
    _check(MODULE_GLOBAL_SRC, 'False False\n0\n')


def test_int_param_missing_read_is_none():
    _check(INT_PARAM_SRC, 'True False False True\n')


def test_classattr_dict_literal_is_initialized():
    _check(CLASSATTR_DICT_SRC,
           '2 2 0 True False\n4 None x 1.5 True True True\n')


if __name__ == '__main__':
    test_unknown_domain_get_of_zero_is_not_none()
    test_field_get_of_zero_is_not_none()
    test_module_global_get_of_zero_is_not_none()
    test_int_param_missing_read_is_none()
    test_classattr_dict_literal_is_initialized()
    print('PASS: a dict read of a stored 0 is not None in the four '
          'remainder shapes; class-body dict literals are initialized')