#!/usr/bin/env python3
"""A dict slot in a MID-CALL or LIST-LITERAL spread must reach the callee as the dict.

Companion to `test_gir_tuple_spread_dict_slot.py`, which pins the two LEADING
tuple-spread shapes (`f(*({"k": 1}, 3))`, `f(*t)` with `t` a tuple local).
This file pins the other two shapes the same fix covers
(`_spread_slot_nodes` + the parameter cursor in `gen_module_impl`,
`mojo/backend_gimple/module_gen.py`, commit 066b97719):

- mid-call spread, tuple literal: `f(1, *({"k": 1}, 3))` -- the spread's
  slots land on parameters 2..3, not 1..2. The old per-argument walk saw
  the whole `*` node as ONE argument at the enumerate index, so the dict
  slot contributed no evidence for `b`, `b` stayed an `int64_t` box and
  the callee printed the dict's ADDRESS (`1 4341869408 3` measured on the
  pre-fix code, merge-base 1d8b7d091).
- mid-call spread, tuple local: `f(1, *t)` with `t = ({"k": 1}, 3)` --
  same cursor, with the slots resolved through the local's single binder.
- list-LITERAL spread: `f(*[{"k": 1}, 3])` -- the `ListExpr` branch of
  `_spread_slot_nodes`; pre-fix this printed the address too
  (`4303580640 3` measured).
- list-VARIABLE spread: `f(*t)` and `f(1, *t)` with `t = [{"k": 1}, 3]`.
  The unknown-arity arm of `lower_call_args`: the expansion in
  `_expand_sole_spread_into_fixed_slots` used to decline a list/dict
  parameter and pass the whole list as slot 0, so the callee's dict slot
  printed a garbage dict (the list-variable spread garbage, fixed).

CONTROL: the direct mid-call `f(1, {"k": 1}, 3)` already printed the dict
before the fix and must keep doing so.

Every program is compiled and RUN through the gimple backend by
`tools/pydiff.py` and compared with CPython (~1 s per program, no
self-hosted binary needed -- the defect is on the reference path).

    python3 test_gir_spread_dict_midcall_listliteral.py
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'tools'))
import pydiff  # noqa: E402

HEAD3 = (
    'def f(a, b, c):\n'
    '    print(a, b, c)\n'
    '\n'
)
HEAD2 = (
    'def f(a, b):\n'
    '    print(a, b)\n'
    '\n'
)

PROGRAMS = {
    # Mid-call spread of a tuple LITERAL: slots land on b and c.
    'mid_literal': HEAD3 + 'print(f(1, *({"k": 1}, 3)))\n',
    # Mid-call spread of a function-local tuple variable.
    'mid_local': HEAD3 + (
        'def h():\n'
        '    t = ({"k": 1}, 3)\n'
        '    return f(1, *t)\n'
        '\n'
        'print(h())\n'
    ),
    # Leading spread of a LIST literal (the ListExpr slot branch).
    'list_literal': HEAD2 + 'print(f(*[{"k": 1}, 3]))\n',
    # Leading spread of a list VARIABLE: the unknown-arity arm, whose
    # callee parameter is typed `MojoDict *` by the spread evidence.
    'list_var': HEAD2 + (
        'def h():\n'
        '    t = [{"k": 1}, 3]\n'
        '    return f(*t)\n'
        '\n'
        'print(h())\n'
    ),
    # Mid-call spread of a list VARIABLE: the same arm, landing on b and c.
    'list_var_midcall': HEAD3 + (
        'def h():\n'
        '    t = [{"k": 1}, 3]\n'
        '    return f(1, *t)\n'
        '\n'
        'print(h())\n'
    ),
    # CONTROL: a direct mid-call dict argument already printed the dict.
    'direct_mid': HEAD3 + 'print(f(1, {"k": 1}, 3))\n',
}


class SpreadDictMidcallListLiteral(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = os.path.join(HERE, '.tmp')
        os.makedirs(scratch, exist_ok=True)
        cls._tmp = tempfile.TemporaryDirectory(dir=scratch)
        cls.paths = {}
        for name, text in PROGRAMS.items():
            path = os.path.join(cls._tmp.name, name + '.py')
            with open(path, 'w') as fh:
                fh.write(text)
            cls.paths[name] = path

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _check(self, name):
        res = pydiff.run_child(self.paths[name])
        self.assertEqual(
            res.get('verdict'), 'OK',
            '%s: %s\nwant (CPython): %r\ngot  (compiled): %r\n%s' % (
                name, res.get('verdict'), res.get('want'), res.get('got'),
                res.get('detail', '')))

    def test_dict_slot_reaches_the_callee_from_midcall_and_list_spreads(self):
        self._check('mid_literal')
        self._check('mid_local')
        self._check('list_literal')

    def test_dict_slot_reaches_the_callee_from_list_variable_spreads(self):
        self._check('list_var')
        self._check('list_var_midcall')

    def test_direct_midcall_dict_argument_unchanged(self):
        self._check('direct_mid')


if __name__ == '__main__':
    unittest.main()
