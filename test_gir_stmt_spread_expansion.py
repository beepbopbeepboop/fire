#!/usr/bin/env python3
"""A bare-statement call must expand a spread with the SAME element pairs as an expression call.

`_gen_stmt_ExprStmt` (`mojo/backend_gimple/emit_stmts.py`) builds
`arg_pairs = [_lower_stmt_arg(gen, a) for a in node.value.args]` -- ONE pair per
source argument, with a `*spread` passed through as the whole container -- and
then lets `_expand_sole_spread_into_fixed_slots` re-pack the values into a fresh
list and read them back by parameter type. The expression path instead goes
through `lower_call_args` (`mojo/backend_gimple/emit_calls.py`), whose tuple-slot
arm expands a recorded tuple into its own per-slot pairs with `_tuple_elem_value`.

The two lowerings disagree observably. A tuple whose first slot is a dict,
spread into a callee whose parameter is `Dict[String, Int]`:

    def f(a: Dict[String, Int], b: Int):
        print(a, b)

    def h():
        t = ({"k": 1}, 3)
        return f(*t)          # expression: prints {'k': 1} 3   (already OK)

    print(h())

but the same call as a BARE STATEMENT prints garbage (`{'0?': 3, '0?': 3} 0`),
because the packing path stores the dict as an int word and reads it back as the
dict's element type. This is the duplicated-implementation half of the parent
doc's arm: one spread expansion is the rule, and the statement twin must use it
(or preserve the same slot evidence).

The controls are the expression twin above (already OK) and a statement call over
an all-int tuple (already OK): a fix must keep both.

Every program is compiled and RUN through the gimple backend by `tools/pydiff.py`
and compared with CPython. ~1 s per program (gcc), no self-hosted binary needed.

    python3 test_gir_stmt_spread_expansion.py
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
    # The defect: a bare-statement spread whose tuple has a dict slot.
    'stmt_dict': ANN + (
        'def h():\n'
        '    t = ({"k": 1}, 3)\n'
        '    f(*t)\n'
        '\n'
        'h()\n'
    ),
    'stmt_dict_literal': ANN + 'f(*({"k": 1}, 3))\n',
    # CONTROL: the expression twin of the same call already prints the dict.
    'expr_dict': ANN + (
        'def h():\n'
        '    t = ({"k": 1}, 3)\n'
        '    return f(*t)\n'
        '\n'
        'print(h())\n'
    ),
    # A known-arity spread into a callee with `*extra` (the binder's shape):
    # one expansion for the statement and the expression twin alike. Before
    # the kinds were carried through, the binder indexed the expanded pairs
    # against the source nodes and raised IndexError (expression) or packed a
    # stale container (statement).
    'stmt_star_extra_tuple': (
        'def k(a=3, *extra):\n'
        '    print(a, len(extra), extra)\n'
        'def h():\n'
        '    t = (7, 8)\n'
        '    k(*t)\n'
        '\n'
        'h()\n'
    ),
    'expr_star_extra_tuple': (
        'def k(a=3, *extra):\n'
        '    print(a, len(extra), extra)\n'
        'def h():\n'
        '    t = (7, 8)\n'
        '    return k(*t)\n'
        '\n'
        'print(h())\n'
    ),
    # CONTROL: an all-int statement spread already matches CPython.
    'stmt_ints': (
        'def add3(a, b, c):\n'
        '    print(a + b + c)\n'
        '\n'
        'def h():\n'
        '    t = (1, 2, 3)\n'
        '    add3(*t)\n'
        '\n'
        'h()\n'
    ),
}


class StmtSpreadExpansion(unittest.TestCase):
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

    def test_statement_spread_matches_the_expression_twin(self):
        self._check('stmt_dict')
        self._check('stmt_dict_literal')

    def test_known_arity_spread_into_star_extra_matches_cpython(self):
        self._check('stmt_star_extra_tuple')
        self._check('expr_star_extra_tuple')

    def test_expression_twin_and_int_statement_unchanged(self):
        self._check('expr_dict')
        self._check('stmt_ints')


if __name__ == '__main__':
    unittest.main()
