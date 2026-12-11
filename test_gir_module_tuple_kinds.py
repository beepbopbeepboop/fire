#!/usr/bin/env python3
"""A module-scope tuple variable must keep its slot kinds, exactly as a function-local one does.

The tuple-slot tables (`_tuple_slot_types`, `_actual_types`, the kind rows) are
recorded when a tuple literal is lowered and carried across a plain copy by
`carry_value_info` (`mojo/backend_gimple/emit_infra.py`). At MODULE scope the same
programs lose the facts: a tuple whose first slot is a dict

    t = ({"k": 1}, 3)

prints the dict when the tuple is destructured (`a, b = t`), indexed (`t[0]`) or
spread (`f(*t)`) inside a function, and prints the dict's ADDRESS (or, through the
statement spread's packing path, garbage) when the same three shapes stand at
module scope. This is the parent doc's "tuple VARIABLE spread" shape at the one
scope it did not measure; the value facts must survive in `_toplevel` too.

The controls are the three function-scope twins (already OK) and a module-scope
all-int tuple (already OK): a fix must keep them.

Every program is compiled and RUN through the gimple backend by `tools/pydiff.py`
and compared with CPython. ~1 s per program (gcc), no self-hosted binary needed.

    python3 test_gir_module_tuple_kinds.py
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'tools'))
import pydiff  # noqa: E402

ANN = (
    'def f(a: Dict[String, Int], b: Int):\n'
    '    print(a, b)\n'
    '\n'
)

PROGRAMS = {
    # The defect: module scope loses the dict slot's kind three ways.
    'mod_destructure': 't = ({"k": 1}, 3)\na, b = t\nprint(a, b)\n',
    'mod_index': 't = ({"k": 1}, 3)\nprint(t[0], t[1])\n',
    'mod_spread': ANN + 't = ({"k": 1}, 3)\nprint(f(*t))\n',
    # CONTROL: the function-scope twins already print the dict.
    'fn_destructure': (
        'def h():\n'
        '    t = ({"k": 1}, 3)\n'
        '    a, b = t\n'
        '    print(a, b)\n'
        '\n'
        'h()\n'
    ),
    # CONTROL: a module-scope all-int tuple already matches CPython.
    'mod_ints': 't = (1, 2, 3)\na, b, c = t\nprint(a + b + c)\n',
}


class ModuleTupleKinds(unittest.TestCase):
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

    def test_module_scope_tuple_keeps_the_dict_slot(self):
        self._check('mod_destructure')
        self._check('mod_index')
        self._check('mod_spread')

    def test_function_scope_twin_and_int_tuple_unchanged(self):
        self._check('fn_destructure')
        self._check('mod_ints')


if __name__ == '__main__':
    unittest.main()
