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

    def test_negative_default_padding_module_call_has_no_cast_text(self):
        # The gimple_codegen.py:5696 shape (bugs/CODEGEN_selfhost_build_gcc_
        # failures): a delegating wrapper method calls an IMPORTED module
        # function, omitting `hint_names=None` / `hint_star=-2` and writing
        # only the trailing `binder_bound` keyword. The free-function padding
        # path must materialize -2 as a magnitude temp plus a negation, never
        # `(int64_t)-2` / `(int)-2` cast text -- gcc's whole-closure self-host
        # build rejected the cast spelling with "expected expression before
        # '-' token" at the wrapper's call line.
        ci = dump_full({
            'mod.py': ('def expand(a, b, c, hint_names=None, hint_star=-2, '
                       'binder_bound=False):\n'
                       '    return hint_star\n'),
            't.py': ('import mod as ggc\n'
                     'class W:\n'
                     '    def w(self, a, binder_bound=False):\n'
                     '        return ggc.expand(self, a, a, binder_bound=binder_bound)\n'
                     'print(W().w(1, True))\n')}, 't.py')
        self.assertNotIn('(int64_t)-', ci)
        self.assertNotIn('(int)-', ci)

    def test_second_sibling_subclass_emits_inherited_base_methods(self):
        # The emit_nvidia `_f8_*` shape (bugs/CODEGEN_selfhost_build_gcc_
        # failures, locus 1): TWO sibling modules each define a subclass of
        # one shared base in a third module. The first sibling compiled
        # grafted the base's methods and emitted them under the subclass
        # name; the second sibling's import reconciliation lacked the
        # base's stmts (already-compiled direct imports were skipped and
        # the shared transitive list had been cleared by the first
        # sibling), so the merge found no base and emitted NO inherited
        # bodies while the subclass's own call sites named them — gcc
        # implicit declarations in the whole-closure self-host build.
        # Both subclasses must emit a definition AND a prototype for the
        # inherited method.
        ci = dump_full({
            'base.py': ('class Base:\n'
                        '    def _bmeth(self):\n'
                        '        self.x = {}\n'
                        '        return self.x\n'),
            'suba.py': ('from base import Base\n'
                        'class SubA(Base):\n'
                        '    def __init__(self):\n'
                        '        self._bmeth()\n'),
            'subb.py': ('from base import Base\n'
                        'class SubB(Base):\n'
                        '    def __init__(self):\n'
                        '        self._bmeth()\n'),
            'agg.py': ('import suba as _sa\n'
                       'import subb as _sb\n'
                       'def use():\n'
                       '    a = _sa.SubA()\n'
                       '    b = _sb.SubB()\n'
                       '    return 0\n'),
            'main.py': 'from agg import use\nprint(use())\n'}, 'main.py')
        self.assertIn('suba_SubA__bmeth (SubA * self)', ci)
        self.assertIn('subb_SubB__bmeth (SubB * self)', ci)
        self.assertIn('subb_SubB__bmeth (SubB *);', ci)

    def test_annotated_object_field_not_retyped_by_ctor_evidence(self):
        # The ClosureLoader.gen shape (bugs/CODEGEN_selfhost_build_gcc_
        # failures, locus 1b): `self.gen: object = gen` in `__init__`, the
        # gen forwarded through a helper whose own parameter call-site
        # evidence types `Gen *`, and `resolve` calling a Gen method on the
        # field. The constructor-call evidence used to retype the FIELD
        # `Gen *` while the defining gen kept the parameter `int64_t` --
        # gcc's "non-trivial conversion" in var_decl/component_ref in the
        # whole-closure self-host build. The field annotation pins both
        # sides to the word; the method call dispatches dynamically.
        ci = dump_full({'t.py': (
            'class Gen:\n'
            '    def _module_candidate_paths_from(self, ref, imp):\n'
            '        return [ref]\n'
            'def _run_pipeline():\n'
            '    gen = Gen()\n'
            '    gen._tsolve = _solve(gen, "a")\n'
            '    return gen._tsolve\n'
            'def _solve(gen, ref):\n'
            '    h = Holder(gen)\n'
            '    return h.resolve(ref)\n'
            'class Holder:\n'
            '    def __init__(self, gen):\n'
            '        self.gen: object = gen\n'
            '        self._parsed: dict = {}\n'
            '    def resolve(self, ref):\n'
            '        for path in self.gen._module_candidate_paths_from(ref, "x"):\n'
            '            if path:\n'
            '                return path\n'
            '        return None\n'
            'print(_run_pipeline())\n')}, 't.py')
        td = ci[ci.index('typedef struct Holder {'):]
        td = td[:td.index('} Holder;')]
        self.assertIn('int64_t gen;', td)
        self.assertNotIn('Gen * gen;', td)
        self.assertIn('Holder___init__ (Holder * self, int64_t gen)', ci)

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
