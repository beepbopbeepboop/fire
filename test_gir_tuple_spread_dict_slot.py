#!/usr/bin/env python3
"""A dict slot read out of a spread tuple must reach an untyped parameter as the dict.

The tuple-slot spread arm (`lower_call_args` in
`mojo/backend_gimple/emit_calls.py`) finds the slot's recorded ctype
(`_tuple_slot_types`, or the callee's `-> tuple[...]` row) and reads each slot with
`_tuple_elem_value` (`mojo/middle/loops_shared.py`). For a slot whose recorded
ctype is a POINTER (`MojoDict *`), `_tuple_elem_value`'s pointer branch reads the
word and casts it into a typed temp -- but the arm never records that temp as the
pointer VIEW it is, so the call's C coercion hands the callee's untyped
(`int64_t`) parameter the dict's ADDRESS. `print` then renders it as a decimal.

The DIRECT call `f({"k": 1}, 3)` already prints `{'k': 1} 3`, and so does a spread
of a SET slot (`f(*({1, 2}, 3))`): the dict slot is the odd one. Both are controls
here -- a fix must not make the direct call or the set slot start printing
addresses.

Every program is compiled and RUN through the gimple backend by `tools/pydiff.py`
and compared with CPython. ~1 s per program (gcc), no self-hosted binary needed:
the defect is on the reference path.

    python3 test_gir_tuple_spread_dict_slot.py
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'tools'))
import pydiff  # noqa: E402

HEAD = (
    'def f(a, b):\n'
    '    print(a, b)\n'
    '\n'
)

PROGRAMS = {
    # Tuple LITERAL spread: `_tuple_slot_types` keyed by the literal's temp.
    'expr_literal': HEAD + 'print(f(*({"k": 1}, 3)))\n',
    # Function-local tuple variable: the same record re-keyed by the local name.
    'expr_local': HEAD + (
        'def h():\n'
        '    t = ({"k": 1}, 3)\n'
        '    return f(*t)\n'
        '\n'
        'print(h())\n'
    ),
    # CONTROL: a direct dict argument already prints the dict.
    'direct_dict': HEAD + 'print(f({"k": 1}, 3))\n',
    # CONTROL: a SET slot through the same arm already prints the set.
    'expr_set_slot': HEAD + 'print(f(*({1, 2}, 3)))\n',
}


class TupleSpreadDictSlot(unittest.TestCase):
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

    def test_dict_slot_reaches_the_callee_as_a_dict(self):
        self._check('expr_literal')
        self._check('expr_local')

    def test_direct_dict_argument_and_set_slot_unchanged(self):
        self._check('direct_dict')
        self._check('expr_set_slot')


if __name__ == '__main__':
    unittest.main()
