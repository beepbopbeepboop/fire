"""Regressions found while making `fire.py build fire.py` succeed again.

Each case dumps a tiny program through `fire.py --dump-full` and inspects the
generated C, so no gcc or dylib build is needed:

* a PEP 695 `type X = Literal[...]` statement is a lazy alias, not an eager
  assignment (it made the stdlib dylib export an undefined `_typing_Literal`);
* a defaulted bool / negative-int parameter padded into a call reaches GIMPLE
  as an SSA temp, never `mojo_box_from_bool ((int64_t)0)` or `(int64_t)-2`;
* a function-scoped class's hidden `_clscell_<attr>` fields are in the typedef
  of a class defined in an imported module.
"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def dump_full(files: dict, entry: str) -> str:
    with tempfile.TemporaryDirectory(dir=os.path.join(HERE, '.tmp') if os.path.isdir(os.path.join(HERE, '.tmp')) else None) as d:
        for name, text in files.items():
            with open(os.path.join(d, name), 'w') as f:
                f.write(text)
        r = subprocess.run([sys.executable, os.path.join(HERE, 'fire.py'), '--dump-full', entry],
                           cwd=d, capture_output=True, text=True, timeout=600)
        out = os.path.join(d, os.path.splitext(entry)[0] + '.ci')
        assert os.path.exists(out), r.stdout + r.stderr
        return open(out).read()


class TestGirBuildOperands(unittest.TestCase):
    def test_type_statement_is_lazy(self):
        ci = dump_full({'t.py': 'from typing import Literal\ntype B = Literal["a", "b"]\nprint(1)\n'}, 't.py')
        self.assertNotIn('_funcptr_typing_Literal', ci)

    def test_bool_default_padding_is_ssa(self):
        ci = dump_full({'t.py': (
            'class P:\n'
            '    def pf(self, decs, is_async=False):\n'
            '        return is_async\n'
            '    def g(self):\n'
            '        return self.pf([])\n'
            'print(P().g())\n')}, 't.py')
        self.assertNotIn('mojo_box_from_bool ((int64_t)', ci)

    def test_negative_default_padding_has_no_cast_of_negative_literal(self):
        ci = dump_full({'t.py': (
            'class G:\n'
            '    def inner(self, a, star=-2, tail=0):\n'
            '        return star\n'
            '    def w(self, a):\n'
            '        return self.inner(a)\n'
            'print(G().w(1))\n')}, 't.py')
        self.assertNotIn('(int64_t)-', ci)

    def test_function_scoped_class_cell_fields_reach_imported_typedef(self):
        ci = dump_full({
            'm.py': ('class Interp:\n    def __init__(self):\n'
                     '        class Lit:\n            inf = float("inf")\n'
                     '        self.lit = Lit\n'),
            'main.py': 'def main():\n    from m import Interp\n    Interp()\nmain()\n'}, 'main.py')
        td = ci[ci.index('typedef struct Lit {'):]
        td = td[:td.index('} Lit;')]
        self.assertIn('_clscell_inf', td)


if __name__ == '__main__':
    unittest.main()
