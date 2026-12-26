#!/usr/bin/env python3
"""The whole-closure type solver (mojo/tsolve, doc/TYPE_SOLVER.md, section 4).

Pure unit tests: no backend, no compile. Each `join` row, each `from_annotation`
row, each `ret_ctype` row is checked; then small programs are summarized and
solved and their return types compared with what the language means.

Run directly: python3 test_tsolve.py   (exit 0 when every case passes)
"""
import os
import sys
import unittest

import fire_compiler as N
import ast_rewriter
from mojo.tsolve import lower, sty, solve_closure
from mojo.tsolve.summarize import ModuleFile
from mojo.tsolve.sty import (BOT, BOOL, DYN, FLOAT, FUNC, INT, NONE, STR,
                             dict_of, from_annotation, join, list_of, set_of,
                             struct_of, tuple_of)


def _parse(src):
    return ast_rewriter.rewrite(N.Parser(N.py_tokenize(src)).parse_module())


class _Files:
    """An in-memory closure: `load` resolves a module ref to '/t/<ref>.py'."""

    def __init__(self, files):
        self.files = files  # {ref: source}

    def resolve(self, ref, importer):
        if ref not in self.files:
            return None
        return ModuleFile('/t/' + ref + '.py', _parse(self.files[ref]))


def _solve(files, root='main'):
    f = _Files(files)
    stmts = _parse(files[root])
    return solve_closure('/t/' + root + '.py', stmts, f)


def _ret(files, name, mod='main', root='main'):
    sol = _solve(files, root)
    t = sol.ret_sty('/t/' + mod + '.py', name)
    return None if t is None else t.key


class JoinTable(unittest.TestCase):
    """doc/TYPE_SOLVER.md 2.1, rules 1-4 of `join`, row by row."""

    def test_bot_is_the_identity(self):
        self.assertIs(join(BOT, INT), INT)
        self.assertIs(join(STR, BOT), STR)
        self.assertIs(join(BOT, BOT), BOT)

    def test_equal_types_join_to_themselves(self):
        self.assertIs(join(INT, INT), INT)
        self.assertIs(join(list_of(STR), list_of(STR)), list_of(STR))

    def test_none_joined_with_a_pointer_is_the_pointer(self):
        for t in (STR, list_of(INT), tuple_of([INT]), dict_of(STR, INT),
                  set_of(INT), struct_of('Tok')):
            self.assertIs(join(NONE, t), t)
            self.assertIs(join(t, NONE), t)

    def test_none_joined_with_a_scalar_is_dyn(self):
        for t in (INT, FLOAT, BOOL, FUNC):
            self.assertIs(join(NONE, t), DYN)
            self.assertIs(join(t, NONE), DYN)

    def test_dyn_absorbs(self):
        self.assertIs(join(DYN, INT), DYN)
        self.assertIs(join(STR, DYN), DYN)

    def test_scalars_of_different_kinds_are_dyn(self):
        self.assertIs(join(BOOL, INT), DYN)
        self.assertIs(join(BOOL, FLOAT), DYN)
        self.assertIs(join(STR, list_of(STR)), DYN)
        self.assertIs(join(struct_of('A'), struct_of('B')), DYN)

    def test_int_joined_with_float_is_float(self):
        # Numeric promotion (doc/TYPE_SOLVER.md 2.1 rule 4, as amended by the
        # S2 shadow measurement): Python promotes int op float to float, and the
        # backend emits `double` for both corpus rows that reach this join
        # (`scaled: n * SCALE`, `g: x = 9; x /= 2`). `dyn` lowers to the boxed
        # word, so the old rule reported those two returns as `int64_t`.
        self.assertIs(join(INT, FLOAT), FLOAT)
        self.assertIs(join(FLOAT, INT), FLOAT)
        # The promotion applies inside containers too, elementwise.
        self.assertIs(join(list_of(INT), list_of(FLOAT)), list_of(FLOAT))
        self.assertIs(join(tuple_of([INT, STR]), tuple_of([FLOAT, STR])),
                      tuple_of([FLOAT, STR]))

    def test_containers_join_elementwise(self):
        self.assertIs(join(list_of(INT), list_of(BOT)), list_of(INT))
        self.assertIs(join(list_of(INT), list_of(STR)), list_of(DYN))
        self.assertIs(join(set_of(INT), set_of(INT)), set_of(INT))
        self.assertIs(join(dict_of(STR, INT), dict_of(STR, NONE)), dict_of(STR, DYN))

    def test_tuples_of_one_arity_join_slotwise(self):
        self.assertIs(join(tuple_of([INT, STR]), tuple_of([INT, STR])), tuple_of([INT, STR]))
        # None joined with str is str (rule 2), so the slot keeps str.
        self.assertIs(join(tuple_of([INT, STR]), tuple_of([INT, NONE])),
                      tuple_of([INT, STR]))
        self.assertIs(join(tuple_of([INT, STR]), tuple_of([STR, STR])),
                      tuple_of([DYN, STR]))

    def test_tuples_of_different_arity_give_a_list_of_all_slots(self):
        self.assertIs(join(tuple_of([INT]), tuple_of([INT, INT])), list_of(INT))
        self.assertIs(join(tuple_of([INT]), tuple_of([STR, STR])), list_of(DYN))

    def test_a_tuple_joined_with_a_list_is_a_list(self):
        self.assertIs(join(tuple_of([INT, INT]), list_of(INT)), list_of(INT))
        self.assertIs(join(list_of(INT), tuple_of([INT, STR])), list_of(DYN))

    def test_cap_limits_nesting_to_depth_three(self):
        deep = list_of(list_of(list_of(list_of(INT))))
        self.assertIs(sty.cap(deep), list_of(list_of(list_of(DYN))))
        ok = list_of(list_of(list_of(INT)))
        self.assertIs(sty.cap(ok), ok)

    def test_join_is_capped(self):
        deep = list_of(list_of(list_of(list_of(INT))))
        self.assertIs(join(deep, deep), sty.cap(deep))


class FromAnnotation(unittest.TestCase):
    """doc/TYPE_SOLVER.md 2.1, `from_annotation`, row by row."""

    CLASSES = {'Tok': 'Tok'}

    def fa(self, text):
        return from_annotation(text, self.CLASSES)

    def test_scalars(self):
        for t in ('int', 'Int', 'Int64'):
            self.assertIs(self.fa(t), INT)
        for t in ('float', 'Float64'):
            self.assertIs(self.fa(t), FLOAT)
        for t in ('bool', 'Bool'):
            self.assertIs(self.fa(t), BOOL)
        for t in ('str', 'String', 'StringLiteral'):
            self.assertIs(self.fa(t), STR)
        self.assertIs(self.fa('None'), NONE)

    def test_containers(self):
        self.assertIs(self.fa('list[str]'), list_of(STR))
        self.assertIs(self.fa('List[Int]'), list_of(INT))
        self.assertIs(self.fa('dict[str, int]'), dict_of(STR, INT))
        self.assertIs(self.fa('Dict[str, list[int]]'), dict_of(STR, list_of(INT)))
        self.assertIs(self.fa('set[str]'), set_of(STR))
        self.assertIs(self.fa('tuple[int, str]'), tuple_of([INT, STR]))
        self.assertIs(self.fa('tuple[int, ...]'), list_of(INT))

    def test_optional_and_union_with_none(self):
        self.assertIs(self.fa('Optional[str]'), STR)
        self.assertIs(self.fa('str | None'), STR)
        self.assertIs(self.fa('None | Tok'), struct_of('Tok'))
        self.assertIs(self.fa('int | None'), DYN)

    def test_a_class_name_is_a_struct(self):
        self.assertIs(self.fa('Tok'), struct_of('Tok'))

    def test_anything_else_is_dyn(self):
        self.assertIs(self.fa('Unknown'), DYN)
        self.assertIs(self.fa(''), DYN)
        self.assertIs(self.fa('list[Unknown]'), list_of(DYN))
        self.assertIs(self.fa('Span[Int]'), DYN)

    def test_commas_inside_brackets_do_not_split(self):
        self.assertIs(self.fa('dict[str, tuple[int, str]]'),
                      dict_of(STR, tuple_of([INT, STR])))


class LowerRows(unittest.TestCase):
    """doc/TYPE_SOLVER.md 2.4: `ret_ctype`, row by row."""

    class _Gen:
        def _resolve_type(self, name):
            return name + ' *'

    def test_every_row(self):
        g = self._Gen()
        rows = [(BOT, 'void'), (NONE, 'void'), (BOOL, '_Bool'), (INT, 'int64_t'),
                (FUNC, 'int64_t'), (DYN, 'int64_t'), (FLOAT, 'double'),
                (STR, 'char *'), (list_of(INT), 'MojoList *'),
                (tuple_of([INT]), 'MojoList *'), (dict_of(STR, INT), 'MojoDict *'),
                (set_of(INT), 'MojoSet *'), (struct_of('Tok'), 'Tok *')]
        for t, c in rows:
            self.assertEqual(lower.ret_ctype(g, t), c, t.key)


class NoneReturnShapes(unittest.TestCase):
    """A solved `none` does not name a C return type on its own.

    The backend emits `void` for a function that never produces a value (`pass`, a
    bare `return`, or `return f()` where `f` is itself void) and the boxed word
    `int64_t` for one whose `return` produces Python's `None` — both measured — and
    it never ADOPTS `void` (`_is_boxable_ctype('void')` is False, so
    `_return_disagreement('void', 'int64_t')` is `conflict`). Lowering every `none`
    to `void` therefore froze a `void` that disagreed with the definition's own
    measurement on an import-cycle back-edge. `Solution.ret_ctype` now lowers a
    `none` answer by the SHAPE its return sites allow, and claims nothing when they
    do not decide it."""

    class _Gen:
        def _resolve_type(self, name):
            return name + ' *'

    def _answer(self, src, name='f'):
        """(C return type or None, why_none, the solved STy) for `name`."""
        sol = _solve({'main': src})
        return (sol.ret_ctype(self._Gen(), '/t/main.py', name),
                sol.why_none('/t/main.py', name),
                sol.ret_sty('/t/main.py', name))

    def test_pure_fall_off_is_void(self):
        self.assertEqual(self._answer('def f():\n    pass\n'),
                         ('void', '', NONE))

    def test_a_bare_return_is_void(self):
        self.assertEqual(self._answer('def f():\n    return\n'),
                         ('void', '', NONE))

    def test_return_none_is_the_boxed_word(self):
        self.assertEqual(self._answer('def f():\n    return None\n'),
                         ('int64_t', '', NONE))

    def test_a_fall_off_beside_return_none_is_the_word(self):
        # `join_all(['int64_t', 'void'])` is the word, so the fall-off arm does not
        # turn a None-returning body back into a void one (measured on the backend).
        self.assertEqual(self._answer('def f(x):\n    if x:\n        return None\n'),
                         ('int64_t', '', NONE))

    def test_a_bare_return_beside_return_none_is_the_word(self):
        self.assertEqual(self._answer('def f(x):\n    if x:\n        return\n    return None\n'),
                         ('int64_t', '', NONE))

    def test_a_method_returning_none_is_not_claimed(self):
        # `list.sort()` returns None at the source level, but the backend types the
        # return arm itself (measured: the boxed word); the solver does not reproduce
        # that inference, so the cycle probe's `return items.sort()` must decline
        # instead of freezing a `void` the definition's measurement calls a conflict.
        self.assertEqual(self._answer('def f():\n    xs = [1]\n    return xs.sort()\n'),
                         (None, 'none-shape', NONE))

    def test_a_variable_bound_to_none_is_not_claimed(self):
        self.assertEqual(self._answer('def f():\n    x = None\n    return x\n'),
                         (None, 'none-shape', NONE))

    def test_a_join_of_nones_is_not_claimed(self):
        self.assertEqual(self._answer('def f(x):\n    return None if x else None\n'),
                         (None, 'none-shape', NONE))

    def test_a_call_to_a_void_function_is_not_claimed(self):
        # The backend measures `void` here (the call's own inferred return type is
        # void), so answering the word would be a new conflict: decline instead.
        self.assertEqual(self._answer('def f():\n    return g()\ndef g():\n    pass\n'),
                         (None, 'none-shape', NONE))

    def test_a_typed_return_keeps_its_own_lowering(self):
        # The shape rule is consulted for a `none` answer only.
        self.assertEqual(self._answer('def f():\n    return 3\n')[0], 'int64_t')


class Origins(unittest.TestCase):
    """the GIR type solver precision fix, step 1: every flow records its statement's line,
    and why `ret_sty` has no answer."""

    def test_a_return_flow_carries_its_line(self):
        src = 'def f():\n    x = 1\n    return x\n'
        sol = _solve({'main': src})
        fs = sol.prog.fns['/t/main.py\x1ff']
        origins = [fl.origin for fl in sol.prog.flows if fl.dst == fs.ret]
        self.assertIn('/t/main.py:3', origins)

    def test_a_flow_made_while_solving_inherits_its_creators_origin(self):
        # The argument flow `1 -> put.v` exists only once the solver resolves `t.put`,
        # so it is made while solving; it must carry the line of the `return` that
        # made the call (line 6).
        src = ('struct Tok:\n    var kind: String\n'
               '    def put(self, v):\n        return v\n'
               'def use(t: Tok):\n    return t.put(1)\n')
        sol = _solve({'main': src})
        put = sol.prog.fns['/t/main.py\x1fTok.put']
        into_v = [fl for fl in sol.prog.flows if fl.dst == put.param_vars[1]]
        self.assertTrue(into_v)
        self.assertIn('/t/main.py:6', [fl.origin for fl in into_v])

    def test_a_none_receiver_waits_for_the_real_value(self):
        # `x` is `None` and then the dict argument; a transient `None` receiver must give
        # `bot`, not `dyn`, so the answer is the dict's `.get` (the GIR type solver precision fix, 4.2d).
        src = ('def f(d):\n    x = None\n    x = d\n    return x.get("k")\n'
               'def g():\n    return f({"k": "v"})\n')
        self.assertEqual(_ret({'main': src}, 'g'), 'str')

    def test_a_bot_return_site_makes_the_answer_undecided(self):
        # `o.unknown_field` is `bot` (no caller feeds `o`); joining would silently drop it
        # and answer `none`, so the answer must be undecided with reason `bot-return`.
        src = 'def f(o):\n    if o:\n        return o.unknown_field\n    return None\n'
        sol = _solve({'main': src})
        self.assertIsNone(sol.ret_sty('/t/main.py', 'f'))
        self.assertEqual(sol.why_none('/t/main.py', 'f'), 'bot-return')

    def test_isinstance_with_a_dotted_class_narrows(self):
        files = {
            'main': ('import m\ndef f(x):\n    if isinstance(x, m.C):\n        return x.name\n'
                     '    return None\n'),
            'm': 'struct C:\n    var name: String\n',
        }
        self.assertEqual(_ret(files, 'f'), 'str')

    def test_isinstance_and_a_field_on_the_right(self):
        src = ('struct Tok:\n    var name: String\n'
               'def f(x):\n    if isinstance(x, Tok) and x.name:\n        return x.name\n'
               '    return ""\n')
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_a_ternary_narrows_each_arm(self):
        src = 'def f(x):\n    return x if isinstance(x, str) else str(x)\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_the_early_return_idiom_narrows_the_rest_of_the_block(self):
        src = 'def f(x):\n    if not isinstance(x, dict):\n        return None\n    return x\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'dict[dyn, dyn]')

    def test_an_isinstance_tuple_narrows_to_the_join(self):
        # int joined with float is float (numeric promotion), so the narrowed
        # branch and the int fall-through both answer float.
        src = 'def f(x):\n    if isinstance(x, (int, float)):\n        return x\n    return 0\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'float')

    def test_a_rebound_name_is_not_narrowed(self):
        # The soundness guard: `x` is rebound in the branch, so the fact does not apply to it.
        # Without the guard, `x` inside the branch would be narrowed to str, and the join of
        # the two returns would be dyn. With it, both returns are int.
        src = 'def f(x):\n    if isinstance(x, str):\n        x = 1\n        return x\n    return 0\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'int')

    def test_a_dotted_annotation_names_a_closure_class(self):
        files = {
            'main': 'import m\ndef f(x: m.C):\n    return x.name\n',
            'm': 'struct C:\n    var name: String\n',
        }
        self.assertEqual(_ret(files, 'f'), 'str')

    def test_a_staticmethod_called_through_its_class(self):
        src = ('class K:\n    @staticmethod\n    def m(a):\n        return a + "!"\n'
               'def f():\n    return K.m("x")\n')
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_a_classmethod_through_a_module_class(self):
        files = {
            'main': 'import m\ndef f():\n    return m.K.make(1)\n',
            'm': 'class K:\n    @classmethod\n    def make(cls, n):\n        return [n, n]\n',
        }
        self.assertEqual(_ret(files, 'f'), 'list[int]')

    def test_an_other_decorator_stays_undecidable(self):
        src = 'class K:\n    @property\n    def m(self):\n        return 1\n'
        self.assertIsNone(_solve({'main': src}).ret_sty('/t/main.py', 'K.m'))

    def test_a_loose_field_is_shared_by_its_writes_and_reads(self):
        # `cache` is declared by no class: the store in `put` and the read in `get` meet in
        # one loose variable (the GIR type solver precision fix, 4.2f).
        src = ('struct G:\n    var n: Int\n'
               'def put(g):\n    g.cache = {"a": 1}\n'
               'def get(g):\n    return g.cache\n'
               'def main():\n    g = G(1)\n    put(g)\n    return get(g)\n')
        self.assertEqual(_ret({'main': src}, 'main'), 'dict[str, int]')

    def test_a_bare_dict_return_keeps_its_contents(self):
        # `-> dict` fixes the kind; the contents are what flows in (4.2g).
        files = {'main': ('def f() -> dict:\n    return {"a": [1]}\n'
                          'def g():\n    return f()["a"]\n')}
        self.assertEqual(_ret(files, 'g'), 'list[int]')

    def test_a_bare_list_parameter_reads_its_contents(self):
        src = 'def g(x: list):\n    return x[0]\ndef h():\n    return g(["s"])\n'
        self.assertEqual(_ret({'main': src}, 'h'), 'str')

    def test_an_unknown_argument_to_a_bare_list_is_dyn(self):
        src = 'def g(x: list):\n    return x[0]\ndef h():\n    return g(weird())\n'
        self.assertEqual(_ret({'main': src}, 'h'), 'dyn')

    def test_a_cast_helper_keeps_a_dict_argument_and_its_contents(self):
        # `_as_dict` returns its argument typed `dict`. A dict argument keeps its own
        # contents, so the element read through the cast is the literal's (4.2h).
        src = ('def _as_dict(e: object) -> dict:\n    return e\n'
               'def g(gen):\n    c = _as_dict(gen)\n    return c["k"]\n'
               'def h():\n    return g({"k": (1, "s")})\n')
        self.assertEqual(_ret({'main': src}, 'h'), 'tuple[int, str]')

    def test_a_cast_of_an_unknown_value_has_unknown_contents(self):
        # The kind is known (dict) but the contents are not: `dyn`, never an empty answer.
        src = ('struct G:\n    var n: Int\n'
               'def _as_dict(e: object) -> dict:\n    return e\n'
               'def g(gen):\n    c = _as_dict(gen.f)\n    return c["k"]\n'
               'def h():\n    return g(G(1))\n')
        self.assertEqual(_ret({'main': src}, 'h'), 'dyn')

    def test_nested_and_starred_targets_bind_the_right_slots(self):
        # c is the 2.0 slot; `f` returns it or falls through to 0, and int joined
        # with float is float (numeric promotion), so the answer proves the slot.
        src = ('def f(xs):\n    for a, (b, c) in xs:\n        return c\n    return 0\n'
               'def g():\n    return f([(1, ("x", 2.0))])\n')
        self.assertEqual(_ret({'main': src}, 'g'), 'float')
        src2 = ('def h(xs: list[tuple[int, tuple[int, str]]]):\n    for a, (b, c) in xs:\n        return b\n'
                '    return 0\n')
        self.assertEqual(_ret({'main': src2}, 'h'), 'int')
        src3 = 'def k(xs: list[int]):\n    *p, q = xs\n    return p\n'
        self.assertEqual(_ret({'main': src3}, 'k'), 'list[int]')

    def test_a_slice_store_extends_its_container(self):
        src = 'def f(xs: list[int]):\n    xs[0:1] = [2]\n    return xs[0]\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'int')

    def test_a_store_into_an_unmodelled_container_is_decidable(self):
        src = 'def f(a):\n    a[0][1] = 2\n    return 3\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'int')

    def test_a_dict_splat_keeps_the_splatted_values(self):
        src = 'def f(d: dict[str, int]):\n    r = {**d, "k": 1}\n    return r["k"]\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'int')

    def test_a_class_inside_a_function_is_a_value_not_undecidable(self):
        src = 'def f():\n    class K:\n        var n: Int\n    return 1\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'int')

    def test_an_fstring_field_with_quoted_colon_and_bracket_is_decidable(self):
        # Quoted text inside a field is not a format spec (`:`) and not a bracket (`[`).
        src = ('def f(x: str):\n'
               '    return f"{x.split(\'[\')[0]}{\': \' + x if x else \'\'}"\n'
               'def g():\n    return f("a")\n')
        self.assertEqual(_ret({'main': src}, 'g'), 'str')
        self.assertIsNotNone(_solve({'main': src}).ret_sty('/t/main.py', 'f'))

    def test_why_none_names_the_reason(self):
        self.assertEqual(_solve({'main': 'def f():\n    return 1\n'}).why_none('/t/main.py', 'f'), '')
        self.assertEqual(_solve({'main': 'def f() -> Int:\n    return 1\n'}).why_none('/t/main.py', 'f'),
                         'annotated')
        self.assertEqual(_solve({'main': 'def f():\n    yield 1\n'}).why_none('/t/main.py', 'f'),
                         'undecidable')
        self.assertEqual(_solve({'main': 'x = 1\n'}).why_none('/t/main.py', 'nope'), 'not-defined')


class GeneratorExpressionReturn(unittest.TestCase):
    """A generator expression is an iterator the solver does not model. Its function must claim
    NO answer (undecidable), not `dyn`: `dyn` is what S3 erasure reads as "the tagged word".
    `glob._StringGlobber.scandir` returns `((entry, name, path) for ...)`; answered `dyn`, it
    returned `int64_t` into a `MojoList *` local and the glob unit failed to compile
    (the globcompiled gate job, glob.py compiled and run)."""

    def test_a_function_returning_a_generator_expression_is_undecidable(self):
        src = ('def scandir(path):\n'
               '    items = [path, path + "x"]\n'
               '    return ((it, it + "!") for it in items)\n')
        self.assertIsNone(_solve({'main': src}).ret_sty('/t/main.py', 'scandir'))

    def test_a_generator_expression_in_a_method_is_undecidable(self):
        src = ('class S:\n'
               '    @staticmethod\n'
               '    def scandir(path):\n'
               '        return ((it, it) for it in [path])\n')
        self.assertIsNone(_solve({'main': src}).ret_sty('/t/main.py', 'S.scandir'))

    def test_a_list_comprehension_return_is_still_a_list(self):
        src = 'def f():\n    return [it for it in [1, 2]]\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'list[int]')


class KindPins(unittest.TestCase):
    """the GIR type solver precision fix, 4.2g: a bare container annotation fixes the kind."""

    def test_bare_annotations_are_kind_pins(self):
        for text, kind in [('list', 'list'), ('List', 'list'), ('dict', 'dict'), ('Dict', 'dict'),
                           ('set', 'set'), ('Set', 'set'), ('set | None', 'set'), ('None | list', 'list')]:
            self.assertEqual(sty.bare_container_kind(text), kind, text)

    def test_parameterised_and_other_annotations_are_full_pins(self):
        for text in ['list[str]', 'dict[str, int]', 'int', 'list | int', 'Tok', '', None]:
            self.assertEqual(sty.bare_container_kind(text), '', repr(text))

    def test_none_and_bot_add_nothing(self):
        old = list_of(INT)
        self.assertIs(sty.kind_join('list', old, NONE), old)
        self.assertIs(sty.kind_join('list', old, BOT), old)

    def test_a_list_value_joins_its_contents(self):
        self.assertIs(sty.kind_join('list', BOT, list_of(INT)), list_of(INT))
        self.assertIs(sty.kind_join('list', list_of(INT), list_of(STR)), list_of(DYN))

    def test_a_tuple_into_a_list_contributes_its_slots(self):
        self.assertIs(sty.kind_join('list', BOT, tuple_of([INT, INT])), list_of(INT))

    def test_an_unknown_value_makes_the_contents_dyn_and_keeps_the_kind(self):
        self.assertIs(sty.kind_join('list', BOT, DYN), list_of(DYN))
        self.assertIs(sty.kind_join('list', list_of(INT), STR), list_of(DYN))

    def test_a_dict_value_joins_keys_and_values(self):
        self.assertIs(sty.kind_join('dict', BOT, dict_of(STR, INT)), dict_of(STR, INT))
        # `None` joined with int is dyn (the lattice's rule 2), so the value contents widen.
        self.assertIs(sty.kind_join('dict', dict_of(STR, INT), dict_of(STR, NONE)),
                      dict_of(STR, DYN))


class Externs(unittest.TestCase):
    """the GIR type solver precision fix, 4.2a: external modules have CPython's types."""

    def test_os_path_functions_have_their_types(self):
        src = 'import os\ndef f(p):\n    return os.path.basename(p)\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'str')
        src = 'import os\ndef f(p):\n    return os.path.splitext(p)[0]\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_a_from_import_of_an_external_function(self):
        src = 'from os.path import join\ndef f(a, b):\n    return join(a, b)\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_open_and_read(self):
        self.assertEqual(_ret({'main': 'def f(p):\n    return open(p).read()\n'}, 'f'), 'str')
        src = 'def f(p):\n    with open(p) as fh:\n        return fh.read()\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_an_unknown_external_call_is_dyn(self):
        src = 'import weird\ndef f(p):\n    return weird.thing(p)\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'dyn')

    def test_os_path_is_never_a_field_read(self):
        # A closure class with a `path: list` field must not answer for `os.path`.
        src = ('import os\nstruct Resolver:\n    var path: List[Int]\n'
               'def f(p):\n    return os.path.basename(p)\n')
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_os_environ_get_with_a_default(self):
        src = 'import os\ndef f():\n    return os.environ.get("K", "d")\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_enumerate_and_zip(self):
        src = 'def f(xs):\n    for i, x in enumerate(xs):\n        return i\n    return 0\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'int')

    def test_every_callable_row_agrees_with_cpython(self):
        """Each row of externs.FUNCS is a fact about CPython: call the function on a sample
        and compare the result's type name with the row's annotation (risk R4)."""
        import importlib
        from mojo.tsolve import externs
        samples = {
            'os.path.basename': ('a/b.txt',), 'os.path.dirname': ('a/b.txt',),
            'os.path.join': ('a', 'b'), 'os.path.abspath': ('a',), 'os.path.normpath': ('a//b',),
            'os.path.splitext': ('a.b',), 'os.path.split': ('a/b',), 'os.path.exists': ('/',),
            'os.path.isfile': ('/',), 'os.path.isdir': ('/',), 'os.getcwd': (),
            'json.dumps': ({'a': 1},), 'textwrap.dedent': ('  x',), 'textwrap.indent': ('x', '  '),
            'shlex.quote': ('a b',), 'math.floor': (1.5,), 'math.ceil': (1.5,), 'math.sqrt': (4,),
        }
        py_name = {'str': 'str', 'bool': 'bool', 'int': 'int', 'float': 'float', 'tuple[str, str]': 'tuple'}
        for dotted in externs.FUNCS:
            self.assertIn(dotted, samples, 'add a sample for ' + dotted)
            mod_name, rest = dotted.split('.', 1)
            obj = importlib.import_module(mod_name)
            for part in rest.split('.'):
                obj = getattr(obj, part)
            got = type(obj(*samples[dotted])).__name__
            self.assertEqual(got, py_name[externs.FUNCS[dotted]], dotted)


class Summaries(unittest.TestCase):
    """Small programs, summarized and solved; the answers are what the language means."""

    def test_a_literal_return(self):
        self.assertEqual(_ret({'main': 'def f():\n    return 1\n'}, 'f'), 'int')

    def test_none_or_str_is_str(self):
        src = 'def f(x):\n    if x:\n        return "yes"\n    return None\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_a_fall_off_the_end_is_none(self):
        src = 'def f(x):\n    if x:\n        return 1\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'dyn')

    def test_both_branches_return_is_not_a_fall_off(self):
        src = 'def f(x):\n    if x:\n        return 1\n    else:\n        return 2\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'int')

    def test_a_tuple_return(self):
        src = 'def f():\n    return (1, "a")\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'tuple[int, str]')

    def test_a_list_return_of_a_call_result(self):
        src = 'def g():\n    return "s"\ndef f():\n    return [g()]\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'list[str]')

    def test_an_annotation_beats_a_flow(self):
        # `p`'s parameter is annotated int: the str flowing in from `q` is ignored.
        src = ('def p(a: Int):\n    return a\n'
               'def q():\n    return p("s")\n')
        self.assertEqual(_ret({'main': src}, 'q'), 'int')

    def test_an_annotated_return_is_not_inferred(self):
        src = 'def f() -> Int:\n    return 1\n'
        self.assertIsNone(_ret({'main': src}, 'f'))

    def test_a_generator_is_undecidable(self):
        src = 'def f():\n    yield 1\n'
        self.assertIsNone(_ret({'main': src}, 'f'))

    def test_a_decorated_function_is_undecidable(self):
        src = '@staticmethod\ndef f():\n    return 1\n'
        self.assertIsNone(_ret({'main': src}, 'f'))

    def test_a_method_through_self(self):
        src = ('struct Tok:\n'
               '    var kind: String\n'
               '    def __init__(out self, kind: String):\n'
               '        self.kind = kind\n'
               '    def show(self):\n'
               '        return self.kind\n'
               'def use():\n'
               '    t = Tok("x")\n'
               '    return t.show()\n')
        self.assertEqual(_ret({'main': src}, 'use'), 'str')

    def test_a_constructor_call_is_the_struct(self):
        src = ('struct Tok:\n'
               '    var kind: String\n'
               'def make():\n'
               '    return Tok("x")\n')
        self.assertEqual(_ret({'main': src}, 'make'), 'struct:Tok')

    def test_isinstance_narrows_inside_its_branch(self):
        src = ('struct Tok:\n'
               '    var kind: String\n'
               'def n(x):\n'
               '    if isinstance(x, Tok):\n'
               '        return x.kind\n'
               '    return None\n')
        self.assertEqual(_ret({'main': src}, 'n'), 'str')

    def test_field_name_is_unanimous_over_the_classes(self):
        src = ('struct Tok:\n'
               '    var kind: String\n'
               'def h(x: Unknown):\n'
               '    return x.kind\n')
        self.assertEqual(_ret({'main': src}, 'h'), 'str')

    def test_an_fstring_field_with_a_call_is_decidable(self):
        # The call inside the f-string is parsed, so the function is decidable.
        src = ('def p(a: Int):\n    return a\n'
               'def f(x):\n    return f"{p(len(x))}!{x!r:>3}"\n')
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_a_loop_read_before_its_assignment_still_sees_the_variable(self):
        src = ('def f(xs: list[Int]):\n'
               '    last = 0\n'
               '    for x in xs:\n'
               '        if x:\n'
               '            return last\n'
               '        last = x\n'
               '    return last\n')
        self.assertEqual(_ret({'main': src}, 'f'), 'int')

    def test_a_mutual_recursion_across_two_modules_reaches_the_cap(self):
        files = {
            'main': 'import other\ndef f(n):\n    return [other.g(n)]\n',
            'other': 'import main\ndef g(n):\n    return main.f(n)\n',
        }
        self.assertEqual(_ret(files, 'f', 'main'), 'list[list[list[dyn]]]')
        self.assertEqual(_ret(files, 'g', 'other', root='main'), 'list[list[list[dyn]]]')

    def test_a_cross_module_return_is_seen_by_the_importer(self):
        files = {
            'main': 'from other import make\ndef use():\n    return make(3)\n',
            'other': 'def make(n):\n    return [n, n + 1]\n',
        }
        self.assertEqual(_ret(files, 'use', 'main'), 'list[int]')

    def test_a_name_defined_twice_is_undecidable(self):
        src = 'def f():\n    return 1\ndef f():\n    return "s"\n'
        self.assertIsNone(_ret({'main': src}, 'f'))

    def test_an_unknown_construct_is_undecidable(self):
        src = 'def f(x):\n    match x:\n        case 1:\n            return 1\n'
        self.assertIsNone(_ret({'main': src}, 'f'))

    def test_solving_twice_gives_identical_vars(self):
        files = {
            'main': 'import other\ndef f(n):\n    return [other.g(n)]\n',
            'other': 'import main\ndef g(n):\n    return main.f(n)\n',
        }
        a = _solve(files, 'main').prog.vars
        b = _solve(files, 'main').prog.vars
        self.assertEqual([t.key for t in a], [t.key for t in b])


class SelfHostable(unittest.TestCase):
    """The closure compiles `mojo/tsolve`, and the compiled path has no `vars`, no
    `type(x).__module__` and no `getattr`: the self-hosted compiler died on startup
    with `AttributeError: __module__` from `summarize._is_node`."""

    def test_no_reflection_in_the_solver(self):
        import ast
        import glob
        banned = {'vars', 'getattr', 'hasattr', 'setattr', 'type', 'eval', 'exec'}
        offenders = []
        for path in glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                           'mojo', 'tsolve', '*.py')):
            tree = ast.parse(open(path).read())
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                        and node.func.id in banned):
                    offenders.append('%s:%d %s()' % (os.path.basename(path), node.lineno, node.func.id))
                if isinstance(node, ast.Attribute) and node.attr in ('__module__', '__class__', '__dict__'):
                    offenders.append('%s:%d .%s' % (os.path.basename(path), node.lineno, node.attr))
        self.assertEqual(offenders, [])

    def test_find_imports_sees_nested_imports(self):
        from mojo.tsolve import summarize
        import fire_compiler as N
        src = ('import a\n'
               'def f():\n    from b import x\n'
               'class K:\n    def m(self):\n        import c\n'
               'if True:\n    import d\n'
               'try:\n    import e\nexcept Exception:\n    import g\n')
        stmts = N.Parser(N.py_tokenize(src)).parse_module()
        found = []
        summarize._find_imports(stmts, found)
        refs = []
        for st in found:
            refs.append(st.module)
        self.assertEqual(sorted(refs), ['a', 'b', 'c', 'd', 'e', 'g'])


class Slices(unittest.TestCase):
    """`s[a:b]` has its container's type (summarize `slice`, solve `slice`)."""

    def test_a_string_slice_is_a_string(self):
        self.assertEqual(_ret({'main': 'def f(s: str, a: int, b: int):\n    return s[a:b]\n'}, 'f'), 'str')

    def test_none_or_a_string_slice_is_a_string(self):
        src = ('def g(s: str, a: int):\n'
               '    if a > 1:\n        return None\n'
               '    return s[0:a]\n')
        self.assertEqual(_ret({'main': src}, 'g'), 'str')

    def test_a_list_slice_is_the_same_list(self):
        self.assertEqual(_ret({'main': 'def h(xs: list[int]):\n    return xs[1:]\n'}, 'h'), 'list[int]')

    def test_a_tuple_slice_is_a_list_of_its_slots(self):
        src = 'def t():\n    x = (1, 2, 3)\n    return x[1:]\n'
        self.assertEqual(_ret({'main': src}, 't'), 'list[int]')

    def test_a_slice_of_an_unknown_is_not_decided(self):
        self.assertIn(_ret({'main': 'def u(x):\n    return x[1:]\n'}, 'u'), (None, 'dyn'))


class TextArithmetic(unittest.TestCase):
    """`'a' + x` and `'ab' * n` are a str whatever the other operand is (it must be a str / an int or the
    expression raises), so an unknown operand does not make the result `dyn`."""

    def test_concatenation_with_an_unknown_field_is_a_str(self):
        src = "def f(n: int, y):\n    return 'a' + y.name + 'b'\n"
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_repetition_either_way_round_is_a_str(self):
        self.assertEqual(_ret({'main': "def f(n: int):\n    return n * 'ab'\n"}, 'f'), 'str')
        self.assertEqual(_ret({'main': "def f(n: int):\n    return 'ab' * n\n"}, 'f'), 'str')

    def test_a_bytes_literal_is_not_text(self):
        self.assertNotEqual(_ret({'main': "def f(y):\n    return b'a' + y\n"}, 'f'), 'str')

    def test_numeric_addition_promotes_int_to_float(self):
        # `int + float` is a float in Python (and `double` in the backend's C):
        # the join of the operands promotes instead of collapsing to `dyn`.
        self.assertEqual(_ret({'main': 'def f(a: int, b: float):\n    return a + b\n'}, 'f'), 'float')


class Repetition(unittest.TestCase):
    """`x * n` where `x` is a str/list/tuple VARIABLE (not a literal): the result keeps the
    repeated operand's type, whatever the multiplier is (it must be an int or the expression
    raises) -- the solve-time form of `TextArithmetic`'s literal rule.

    The summarizer joined the operands of every `*`, so `text * times` with `text` a str from
    the call sites answered `dyn` (`join(str, int)`): the ERASED rows `params/04:repeat_text`
    and `params/20:describe`/`wrap` in the S2 corpus report (doc/TYPE_SOLVER.md)."""

    def test_a_str_variable_times_an_int_is_a_str(self):
        # params/04_default_bool_flags.py `repeat_text`: the str arrives by call site,
        # after the flow was first evaluated -- the answer waits, then resolves.
        src = ('def repeat_text(text, times=1):\n'
               '    out = text * times\n'
               '    return out\n'
               'def main():\n'
               '    print(repeat_text("ab", 3))\n')
        self.assertEqual(_ret({'main': src}, 'repeat_text'), 'str')

    def test_str_times_int_annotated_is_a_str_either_way_round(self):
        self.assertEqual(_ret({'main': 'def f(s: str, n: int):\n    return s * n\n'}, 'f'), 'str')
        self.assertEqual(_ret({'main': 'def f(s: str, n: int):\n    return n * s\n'}, 'f'), 'str')

    def test_a_parenthesised_str_sum_times_a_count_is_a_str(self):
        # params/20_passthrough_helper.py `describe`: `(text + sep) * count`.
        src = 'def describe(text: str, sep: str, count: int):\n    return (text + sep) * count\n'
        self.assertEqual(_ret({'main': src}, 'describe'), 'str')

    def test_a_str_times_an_unknown_multiplier_is_a_str(self):
        # The determinate operand decides alone, as the literal rule already does
        # (`'ab' * n`): any value the expression produces is a str.
        self.assertEqual(_ret({'main': 'def f(s: str, n):\n    return s * n\n'}, 'f'), 'str')
        self.assertEqual(_ret({'main': 'def f(s: str, b: bool):\n    return s * b\n'}, 'f'), 'str')

    def test_a_list_times_an_int_is_the_same_list(self):
        self.assertEqual(_ret({'main': 'def f(xs: list[int], n: int):\n    return xs * n\n'}, 'f'), 'list[int]')
        self.assertEqual(_ret({'main': 'def f(xs: list[int], n: int):\n    return n * xs\n'}, 'f'), 'list[int]')

    def test_a_tuple_times_an_int_is_a_list_of_its_slots(self):
        # Repetition changes the arity by an unknown factor, so -- like a join of
        # tuples of different arity -- the answer is the list of the joined slots.
        src = 'def f(t: tuple[int, str], n: int):\n    return t * n\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'list[dyn]')

    def test_augmented_repetition_keeps_the_str(self):
        src = ('def rep(text, times=1):\n'
               '    text *= times\n'
               '    return text\n'
               'def main():\n'
               '    print(rep("ab", 2))\n')
        self.assertEqual(_ret({'main': src}, 'rep'), 'str')

    def test_numeric_multiplication_is_unchanged(self):
        self.assertEqual(_ret({'main': 'def f(a: int, b: float):\n    return a * b\n'}, 'f'), 'float')
        self.assertEqual(_ret({'main': 'def f(a: int, b: int):\n    return a * b\n'}, 'f'), 'int')

    def test_an_unknown_repeated_operand_is_not_decided(self):
        # Nothing proves either operand: the term waits, and the answer is declined
        # (the unknown-joins-wait rule), not a guess.
        self.assertIsNone(_ret({'main': 'def f(x, n):\n    return x * n\n'}, 'f'))


class IntFloatPromotion(unittest.TestCase):
    """The two S2 shadow-report rows the lattice decision was reserved for
    (doc/TYPE_SOLVER.md Status 2026-12-08): the backend emits `double`
    where `join(int, float) = dyn` answered the boxed word (ERASED). Both
    corpus shapes, plus the ternary and annotation-union forms of the same join."""

    def test_int_times_a_float_global_is_float(self):
        # pydiff_corpus/flow/35_global_constants.py `scaled`.
        src = ('SCALE = 2.5\n'
               'def scaled(n):\n    return n * SCALE\n'
               'def main():\n    return scaled(4)\n')
        self.assertEqual(_ret({'main': src}, 'scaled'), 'float')

    def test_int_rebound_by_true_division_is_float(self):
        # pydiff_corpus/min/true_division_truncates.py `g`: the int assignment
        # and the `/=` flow join into one variable.
        src = 'def g():\n    x = 9\n    x /= 2\n    return x\n'
        self.assertEqual(_ret({'main': src}, 'g'), 'float')

    def test_a_mixed_ternary_is_float(self):
        src = 'def f(c: bool):\n    return 1 if c else 2.5\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'float')

    def test_an_int_or_float_annotation_is_float(self):
        self.assertEqual(_ret({'main': 'def f(x: int | float):\n    return x\n'}, 'f'), 'float')

    def test_pure_int_and_pure_float_are_unchanged(self):
        self.assertEqual(_ret({'main': 'def f(a: int, b: int):\n    return a + b\n'}, 'f'), 'int')
        self.assertEqual(_ret({'main': 'def f(a: float, b: float):\n    return a + b\n'}, 'f'), 'float')


class DiscardedCalls(unittest.TestCase):
    """A method call whose VALUE is discarded still flows its arguments to the callee's params.

    A method's arg-to-param flows are made when the solver evaluates the `method` term. A term
    whose value goes nowhere (a bare expression statement, an argument of a builtin that discards
    like `print`) is never evaluated, so the callee's params stayed `bot` and every type derived
    from them collapsed: `print(c.open(42))` left `open`'s param unknown and a field written from
    it stayed `none` where the honest answer is the join with the argument's type (the S2 corpus
    run, doc/TYPE_SOLVER.md). Every method term is now the src of a flow, so it is always
    evaluated; the sink variable it joins into is read by nothing."""

    _BOX = ('class Box:\n'
            '    def __init__(self):\n        self.v = None\n'
            '    def set(self, x):\n        self.v = x\n'
            '    def get(self):\n        return self.v\n')

    def test_a_discarded_bare_call_still_types_the_field(self):
        src = self._BOX + 'def main():\n    b = Box()\n    b.set(42)\n    return b.get()\n'
        self.assertEqual(_ret({'main': src}, 'main'), 'dyn')

    def test_a_discarded_printed_call_still_types_the_field(self):
        src = self._BOX + 'def main():\n    b = Box()\n    print(b.set(42))\n    return b.get()\n'
        self.assertEqual(_ret({'main': src}, 'main'), 'dyn')

    def test_a_kept_call_is_unchanged_by_the_sink(self):
        # The same field written by a call whose value is KEPT (`r = b.set("s")`): the answer was
        # already right (`none` joined with a pointer IS that pointer), the sink must not change
        # it (and must not flow the arguments twice).
        src = ('class Box:\n'
               '    def __init__(self):\n        self.v = None\n'
               '    def set(self, x):\n        self.v = x\n        return x\n'
               '    def get(self):\n        return self.v\n'
               'def main():\n    b = Box()\n    r = b.set("s")\n    return b.get()\n')
        self.assertEqual(_ret({'main': src}, 'main'), 'str')

    def test_a_discarded_call_of_an_unknown_receiver_is_not_decided(self):
        # A receiver that never resolves to a class: the call stays unanswered, as before.
        src = ('class Box:\n'
               '    def __init__(self):\n        self.v = None\n'
               '    def set(self, x):\n        self.v = x\n'
               'def main(x):\n'
               '    print(x.set(42))\n'
               '    return 1\n')
        self.assertEqual(_ret({'main': src}, 'main'), 'int')

    def test_the_sink_does_not_leak_into_a_return(self):
        # A method whose return is discarded joins the sink, never a real variable.
        src = ('class Box:\n'
               '    def get(self):\n        return "s"\n'
               'def main():\n'
               '    b = Box()\n'
               '    print(b.get())\n'
               '    return 1\n')
        self.assertEqual(_ret({'main': src}, 'main'), 'int')


class SpreadArguments(unittest.TestCase):
    """A `*`/`**` spread in a call is not an argument of its own (doc/TYPE_SOLVER.md 2.3).

    The parser puts a spread in the same `e.args` list as the positional expressions, and the
    summarizer flowed every entry as one argument: the spread got a positional parameter of its
    OWN, every later positional moved up by one, and the type that flowed was the CONTAINER's.
    `def pick(first, second): return first` called `pick(*xs)` with `xs = [1, 2]` therefore came
    out `list[int]` where it returns `int` — a wrong concrete answer, not an imprecise one. In an
    import-cycle back-edge that answer is FROZEN as the return ctype, so the caller read an
    `int64_t` word as a `MojoList *` (the crash in `test_import_cycle_sigs.py`'s spread case)."""

    def test_a_star_spread_is_not_a_positional_argument(self):
        # Before the fix: 'list[int]' — the container flowed where its element does.
        src = ('def pick(first, second):\n    return first\n'
               'def f():\n    xs = [1, 2]\n    return pick(*xs)\n')
        self.assertIsNone(_ret({'main': src}, 'f'))

    def test_a_double_star_spread_is_not_a_positional_argument(self):
        # Before the fix: `tail`'s second parameter took the DICT's type, so the answer was
        # 'dict[str, float]' for a function that returns `2.5`.
        src = ('def tail(first, second):\n    return second\n'
               'def f():\n    return tail(1, **{"second": 2.5})\n')
        self.assertIsNone(_ret({'main': src}, 'f'))

    def test_a_positional_before_the_star_still_flows(self):
        src = ('def head(first, rest):\n    return first\n'
               'def f():\n    return head("s", *[1, 2])\n')
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_a_keyword_after_the_star_still_flows_by_name(self):
        src = ('def g(first, second):\n    return second\n'
               'def f():\n    return g(*[1], second="s")\n')
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_a_positional_after_the_star_does_not_name_a_parameter(self):
        # `g(*xs, y)` places `y` at an arity only the run time knows: the str must not
        # become g's first parameter.
        src = ('def g(first, second):\n    return first\n'
               'def f():\n    xs = [1, 2]\n    return g(*xs, "s")\n')
        self.assertIsNone(_ret({'main': src}, 'f'))

    def test_the_operand_of_a_spread_is_still_evaluated(self):
        # `pick(*make(2.5))`: the call inside the spread keeps its own argument flows.
        src = ('def make(v):\n    return [v, v]\n'
               'def pick(first, second):\n    return second\n'
               'def f():\n    return pick(*make(2.5))\n')
        self.assertEqual(_ret({'main': src}, 'make'), 'list[float]')


class UnknownJoinsWait(unittest.TestCase):
    """A join with an operand whose value is unknown (`bot`) WAITS instead of answering
    with the resolved operands alone.

    `sty.join`'s bot identity is sound for a variable's state ("nothing arrived yet"), but the
    solver also fed EVALUATED operands through it: an operand that evaluates to `bot` means "a
    value of unknown type flows here", and joining it away under-approximates the value set.
    `x // y if y else None` with no call-site evidence answered `none` — lowered to `void` —
    and an import-cycle back-edge froze that `void` (`_early_return_decision` has no
    disagreement check): the definition was emitted returning nothing and the caller read a
    zero word where python prints the number (the compiled probe printed `0` for `7 // 2`).
    The `has_bot_return` guard (4.3) exists to refuse such an answer; the absorption hid it
    from the guard. The same rule now applies wherever an evaluated `bot` meets a join: the
    `join` term, container contents, the field-name unanimity join and `dict.get` wait
    (`bot`), while growing a RESOLVED container with an unknown element widens the element
    to `dyn` (the append rule, f783d429a). Evidence resolves a wait to the same answer the
    absorption used to guess."""

    def test_a_ternary_of_an_unknown_and_none_does_not_answer_none(self):
        # Before the fix: 'none' — `join(bot, NONE)` absorbed the unknown, so the function
        # answered `void` for one that returns a number at runtime.
        src = 'def f(x, y):\n    return x // y if y else None\n'
        sol = _solve({'main': src})
        self.assertIsNone(sol.ret_sty('/t/main.py', 'f'))
        self.assertEqual(sol.why_none('/t/main.py', 'f'), 'bot')

    def test_evidence_resolves_the_unknown_and_the_join_answers(self):
        src = ('def f(x, y):\n    return x // y if y else None\n'
               'def g():\n    return f(7, 2)\n')
        self.assertEqual(_ret({'main': src}, 'f'), 'dyn')

    def test_a_ternary_of_an_unknown_and_a_str_does_not_answer_str(self):
        # Before the fix: 'str' — the unknown side may not be a str at all.
        src = 'def f(x):\n    return x if x else "s"\n'
        sol = _solve({'main': src})
        self.assertIsNone(sol.ret_sty('/t/main.py', 'f'))

    def test_a_str_evidence_still_answers_str(self):
        src = ('def f(x):\n    return x if x else "s"\n'
               'def g():\n    return f("q")\n')
        self.assertEqual(_ret({'main': src}, 'f'), 'str')

    def test_a_list_of_an_unknown_and_none_keeps_its_unknown(self):
        # Before the fix: 'list[none]' — the contents answered only the None.
        src = 'def f(v):\n    return [v, None]\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'list[bot]')

    def test_list_contents_resolve_with_evidence(self):
        src = ('def f(v):\n    return [v, None]\n'
               'def g():\n    return f(1)\n')
        self.assertEqual(_ret({'main': src}, 'f'), 'list[dyn]')

    def test_a_setitem_of_an_unknown_widens_its_list(self):
        # Before the fix: 'list[int]' — the unknown element was joined away from the
        # resolved contents (the append rule was applied to `append` alone).
        src = 'def f(v):\n    xs = [1]\n    xs[0] = v\n    return xs\n'
        self.assertEqual(_ret({'main': src}, 'f'), 'list[dyn]')

    def test_dict_get_of_unknown_contents_waits(self):
        # Before the fix: 'none' — `d.get("a")` answered None (void) where the run time
        # returns the stored, unknown value.
        src = 'def f(v):\n    d = {"a": v}\n    return d.get("a")\n'
        sol = _solve({'main': src})
        self.assertIsNone(sol.ret_sty('/t/main.py', 'f'))

    def test_dict_get_with_evidence_still_answers(self):
        src = ('def f(v):\n    d = {"a": v}\n    return d.get("a")\n'
               'def g():\n    return f(3)\n')
        self.assertEqual(_ret({'main': src}, 'f'), 'dyn')

    def test_getattr_with_a_default_waits_for_the_unknown_field(self):
        # Before the fix: 'int' — the default answered in place of the unknown field.
        src = 'def f(o):\n    return getattr(o, "m", 5)\n'
        sol = _solve({'main': src})
        self.assertIsNone(sol.ret_sty('/t/main.py', 'f'))

    def test_field_unanimity_waits_for_a_class_whose_field_is_unknown(self):
        # Before the fix: 'int' — B's `n` (never written) was joined away and the read
        # answered only A's pinned type.
        src = ('struct A:\n    var n: Int\n'
               'struct B:\n    var n\n'
               'def h(x: Unknown):\n    return x.n\n')
        sol = _solve({'main': src})
        self.assertIsNone(sol.ret_sty('/t/main.py', 'h'))


class ShadowReportMatching(unittest.TestCase):
    """`tools/tsolve_report.py` (stage S2): a solver row is matched to the backend symbol it names.

    Before this, only a symbol ending in a six-hex overload id was ever matched, and the
    `qual_name_hash` split was done with `rsplit('_', 2)`, so a function whose own name holds an
    underscore was split in the wrong place: 2 of ~8,000 rows matched on the self-host closure."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tools'))
        import tsolve_report
        cls.r = tsolve_report

    def test_overload_hash_is_stripped_only_when_something_precedes_it(self):
        self.assertEqual(self.r.strip_overload_hash('lookup_1b532c'), 'lookup')
        self.assertEqual(self.r.strip_overload_hash('_list_py_files_1bc5c2'), '_list_py_files')
        self.assertEqual(self.r.strip_overload_hash('reset_stats'), 'reset_stats')
        self.assertEqual(self.r.strip_overload_hash('Counter_inc'), 'Counter_inc')
        self.assertEqual(self.r.strip_overload_hash('abcdef'), 'abcdef')

    def test_qualifiers_are_every_suffix_of_the_dotted_name_longest_first(self):
        q = self.r.module_qualifiers('/p/mojo/middle/exprtypes.py', '/p/fire.py')
        self.assertEqual(q, ['mojo_middle_exprtypes', 'middle_exprtypes', 'exprtypes'])
        self.assertEqual(self.r.module_qualifiers('/p/pkg/__init__.py', '/p/fire.py'), ['pkg'])

    def test_a_root_function_matches_its_unqualified_symbol_with_or_without_a_hash(self):
        rows = self.r.match_solver_to_backend(
            {('/p/m.py', 'f'): 'char *', ('/p/m.py', 'g_h'): 'int64_t'},
            {'f_1b532c': 'char *', 'g_h': 'int64_t'}, '/p/m.py')
        st = {k[1]: x for (k, _c, _b, _bc, x) in [r for r in rows if r[0]]}
        self.assertEqual(st, {'f': 'match', 'g_h': 'match'})

    def test_an_imported_function_matches_its_qualified_symbol(self):
        rows = self.r.match_solver_to_backend(
            {('/p/mojo/util.py', 'norm_path'): 'char *'},
            {'mojo_util_norm_path_d719e0': 'char *'}, '/p/fire.py')
        self.assertEqual([r[4] for r in rows if r[0]], ['match'])

    def test_overloads_share_a_base_and_any_agreeing_one_is_a_match(self):
        rows = self.r.match_solver_to_backend(
            {('/p/m.py', 'f'): 'char *'},
            {'f_aaaaaa': 'int64_t', 'f_bbbbbb': 'char *'}, '/p/m.py')
        self.assertEqual([r[4] for r in rows if r[0]], ['match'])
        rows = self.r.match_solver_to_backend(
            {('/p/m.py', 'f'): 'double'},
            {'f_aaaaaa': 'int64_t', 'f_bbbbbb': 'char *'}, '/p/m.py')
        row = [r for r in rows if r[0]][0]
        self.assertEqual(row[4], 'mismatch')
        self.assertEqual(row[3], 'char *,int64_t')

    def test_a_row_with_no_symbol_is_unmatched_and_a_symbol_with_no_row_is_backend_only(self):
        # `g` has no symbol but its module matched `f`, so it is a naming gap ('unmatched'); a module
        # with NO match at all is one this dump did not compile ('not_emitted').
        rows = self.r.match_solver_to_backend(
            {('/p/m.py', 'f'): 'char *', ('/p/m.py', 'g'): 'char *'}, {'f': 'char *', 'other': 'void'}, '/p/m.py')
        self.assertEqual(sorted(r[4] for r in rows), ['backend_only', 'match', 'unmatched'])

    def test_a_module_that_matched_nothing_is_not_emitted(self):
        rows = self.r.match_solver_to_backend({('/p/lib.py', 'f'): 'char *'}, {'other': 'void'}, '/p/m.py')
        self.assertEqual(sorted(r[4] for r in rows), ['backend_only', 'not_emitted'])

    def test_a_reserved_name_matches_its_mojo_renamed_symbol(self):
        # `_safe_name` (mojo/middle/types.py, the one the backend's symbol composers call)
        # emits a C keyword or a reserved C function under a `mojo_`-prefixed name: a free
        # function `double` is `mojo_double` (plus its overload id). The five names whose
        # `mojo_<name>` the runtime itself owns (read/write/open/close/strlen, defined in
        # fire_runtime.c — 84f36c73e) rename to `mojo_fn_<name>` instead, so a method
        # `open` is `Cls_mojo_fn_open`. Without the renamed candidate every such row is
        # SOLVER ONLY (the S2 corpus run).
        rows = self.r.match_solver_to_backend(
            {('/p/m.py', 'Connection.open'): '_Bool', ('/p/m.py', 'double'): 'int64_t'},
            {'Connection_mojo_fn_open': '_Bool', 'mojo_double_9f63a2': 'int64_t'}, '/p/m.py')
        st = {k[1]: x for (k, _c, _b, _bc, x) in [r for r in rows if r[0]]}
        self.assertEqual(st, {'Connection.open': 'match', 'double': 'match'})

    def test_a_reserved_name_that_disagrees_reports_the_renamed_symbol(self):
        rows = self.r.match_solver_to_backend(
            {('/p/m.py', 'Connection.close'): 'void'},
            {'Connection_mojo_fn_close': 'int64_t'}, '/p/m.py')
        row = [r for r in rows if r[0]][0]
        self.assertEqual(row[4], 'mismatch')
        self.assertEqual(row[2], 'Connection_mojo_fn_close')

    def test_the_rename_is_derived_from_the_solver_name(self):
        # `open` is a reserved C function whose `mojo_open` the runtime owns, so the
        # backend's symbol for it is `mojo_fn_open` and the row matches it. A name that
        # is not reserved gets no rename candidate, so it can only ever match its own
        # symbol.
        rows = self.r.match_solver_to_backend(
            {('/p/m.py', 'open'): 'char *'}, {'mojo_fn_open': 'char *'}, '/p/m.py')
        self.assertEqual([r[4] for r in rows if r[0]], ['match'])
        rows = self.r.match_solver_to_backend(
            {('/p/m.py', 'f'): 'char *'}, {'f': 'char *'}, '/p/m.py')
        self.assertEqual([r[4] for r in rows if r[0]], ['match'])

    def test_a_weak_collision_stub_is_not_an_emitted_return_type(self):
        # The `#ifndef _MOJO_STUB_<name>` preamble declares `T name(...);` for names the
        # program does NOT define (a collision guard). It must not be recorded: a solver
        # row for such a name belongs to a module this dump never compiled and has to stay
        # SOLVER ONLY, not false-match the stub. A TYPED prototype (a sibling's extern) is
        # still recorded, and a definition wins over both.
        content = ('#ifndef _MOJO_STUB_swap\n#define _MOJO_STUB_swap\nvoid swap(...);\n#endif\n'
                   'extern int64_t sibling_fn(int64_t);\n'
                   'char * real_fn(int64_t x) {\n  return "x";\n}\n'
                   'void real_fn(int64_t x);\n')
        funcs = self.r.parse_backend_returns_text(content)
        self.assertNotIn('swap', funcs)
        self.assertEqual(funcs.get('sibling_fn'), 'int64_t')
        self.assertEqual(funcs.get('real_fn'), 'char *')

    def test_mismatch_classes(self):
        c = self.r.classify_mismatch
        self.assertEqual(c('dyn', 'int64_t', 'char *'), 'erased')
        self.assertEqual(c('str', 'char *', 'int64_t'), 'refined')
        self.assertEqual(c('list', 'MojoList *', 'int64_t'), 'refined')
        self.assertEqual(c('struct', 'STy *', 'char *'), 'refined')
        self.assertEqual(c('none', 'void', 'int'), 'entry')
        # The backend never ADOPTS `void` (`_is_boxable_ctype('void')` is False, and
        # `_return_disagreement('void', 'int64_t')` is `conflict`), so this row is one
        # to work, not a refinement S3 will land.
        self.assertEqual(c('none', 'void', 'int64_t'), 'conflict')
        self.assertEqual(c('str', 'char *', 'MojoList *'), 'conflict')
        self.assertEqual(c('int', 'int64_t', 'double'), 'conflict')

    def test_generated_symbols_are_recognised(self):
        for g in ('root__mojo_global_get_HERE', '__mojo_register_getattr_cas', '__mgco___genexp_0_body',
                  '_alloc_Node', 'mojo_list_new'):
            self.assertTrue(self.r.is_generated_symbol(g), g)
        for h in ('lookup_1b532c', 'reset_stats', 'cas_lookup'):
            self.assertFalse(self.r.is_generated_symbol(h), h)


class AdoptRefinement(unittest.TestCase):
    """S3: the backend takes the solver's type only for a `refined` row."""

    class _Sol:
        def __init__(self, answer, annotated=False):
            self.answer, self.annotated = answer, annotated
        def knows(self, path, name):
            return True
        def is_annotated(self, path, name):
            return self.annotated
        def ret_ctype(self, gen, path, name):
            return self.answer

    class _Gen:
        def __init__(self, sol):
            self._tsolve = sol
            self._tsolve_on = True
            self._current_filename = '/tmp/m.py'
            self._tsolve_logged = {}
            self._tsolve_ledger = []

    def _adopt(self, answer, measured, annotated=False):
        from mojo.backend_gimple import emit_funcs
        gen = self._Gen(self._Sol(answer, annotated))
        return emit_funcs._adopt_solver_refinement(gen, 'f', 'm.f', measured), gen._tsolve_ledger

    def test_pointer_refines_boxed_word(self):
        got, ledger = self._adopt('char *', 'int64_t')
        self.assertEqual(got, 'char *')
        self.assertEqual(len(ledger), 1)

    def test_bool_refines_boxed_word(self):
        self.assertEqual(self._adopt('_Bool', 'int64_t')[0], '_Bool')

    def test_weak_and_conflict_keep_measured(self):
        self.assertEqual(self._adopt('int64_t', 'char *')[0], 'char *')
        self.assertEqual(self._adopt('double', 'char *')[0], 'char *')
        self.assertEqual(self._adopt('MojoList *', 'char *')[0], 'char *')

    def test_annotated_and_unsolved_keep_measured(self):
        self.assertEqual(self._adopt('char *', 'int64_t', annotated=True)[0], 'int64_t')
        self.assertEqual(self._adopt(None, 'int64_t')[0], 'int64_t')


class MethodAdoption(unittest.TestCase):
    """S3 for methods: a `refined` method return is taken from the solver, as a
    free function's already is (`emit_funcs._gen_struct_method`). Built and run
    through `fire.py build`, the way test_import_cycle_sigs.py does it.

    `Cache.where` returns `self.path` (a `str` field) or `None`. The solver answers
    `char *`; the backend's own inference boxes it to `int64_t`. Before the fix no
    `adopted Cache.where` ledger line exists: the backend kept the boxed word."""

    SOURCE = ('class Cache:\n'
              '    def __init__(self, path):\n'
              '        self.path = path\n'
              '    def where(self, key):\n'
              '        return self.path if key else None\n'
              'def main():\n'
              '    c = Cache("p")\n'
              '    print(c.where(1))\n'
              '    print(c.where(0))\n'
              'main()\n')

    def test_refined_method_return_is_adopted_and_output_matches_python(self):
        import subprocess
        import tempfile
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, 'main.py')
            with open(src, 'w') as f:
                f.write(self.SOURCE)
            expected = subprocess.run([sys.executable, 'main.py'], cwd=d,
                                      capture_output=True, text=True)
            ledger = os.path.join(d, 'ledger.txt')
            env = dict(os.environ, FIRE_TSOLVE_LEDGER=ledger)
            build = subprocess.run([sys.executable, os.path.join(here, 'fire.py'),
                                    'build', '-o', 'prog', 'main.py'],
                                   cwd=d, capture_output=True, text=True, env=env)
            self.assertEqual(build.returncode, 0, build.stderr[-800:])
            got = subprocess.run([os.path.join(d, 'prog')], capture_output=True, text=True)
            self.assertEqual(got.stdout, expected.stdout)
            with open(ledger) as f:
                lines = f.read().splitlines()
        self.assertIn('adopted Cache.where solver=char * measured=int64_t', lines)


class ErasedAdoption(unittest.TestCase):
    """S3 `erased`: a free function the solver answers `dyn` returns the tagged word.

    `make_adder` returns a closure (the backend measures `MojoBoundMethod *`); the
    solver's answer is the honest join `dyn`. It is reached through an import cycle,
    where the solver's early decision froze the word for the back-edge. Before the
    fix the definer kept its pointer and the ledger read `weak a.make_adder
    early=int64_t measured=MojoBoundMethod *` (the solver lost a pointer the backend
    knew, which the ledger treats as a miscompile risk). After it, the definer and the
    early freeze both return the word, the return arm is boxed, and the ledger reads
    `adopted a.make_adder solver=dyn`, with no `weak` line and the output matching
    python.
    """

    FILES = {
        'main.py': 'import a\nprint(a.run())\n',
        'a.py': ('import b\n'
                 'def make_adder(n):\n'
                 '    def add(x):\n'
                 '        return x + n\n'
                 '    return add\n'
                 'def run():\n'
                 '    return b.use()\n'),
        'b.py': ('import a\n'
                 'def use():\n'
                 '    add2 = a.make_adder(2)\n'
                 '    return str(add2(3))\n'),
    }

    def test_erased_return_is_adopted_in_a_cycle_and_output_matches_python(self):
        import subprocess
        import tempfile
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as d:
            for name, text in self.FILES.items():
                with open(os.path.join(d, name), 'w') as f:
                    f.write(text)
            expected = subprocess.run([sys.executable, 'main.py'], cwd=d,
                                      capture_output=True, text=True)
            ledger = os.path.join(d, 'ledger.txt')
            env = dict(os.environ, FIRE_TSOLVE_LEDGER=ledger)
            build = subprocess.run([sys.executable, os.path.join(here, 'fire.py'),
                                    'build', '-o', 'prog', 'main.py'],
                                   cwd=d, capture_output=True, text=True, env=env)
            self.assertEqual(build.returncode, 0, build.stderr[-800:])
            got = subprocess.run([os.path.join(d, 'prog')], capture_output=True, text=True)
            self.assertEqual(got.stdout, expected.stdout)
            self.assertEqual(got.returncode, 0)
            with open(ledger) as f:
                lines = f.read().splitlines()
        self.assertIn('adopted a.make_adder solver=dyn measured=MojoBoundMethod *', lines)
        self.assertEqual([ln for ln in lines if ln.startswith(('weak', 'conflict'))], [])

    def test_only_a_free_function_is_erased(self):
        # The erased arm applies only where a body is given: a method passes its own body
        # (`_gen_struct_method`), a caller that does not own one (or a protocol dunder, see
        # `MethodErasable`) gets the measured answer.
        from mojo.backend_gimple import emit_funcs

        class _Ty:
            kind = 'dyn'

        class _Sol:
            def knows(self, path, name):
                return True
            def is_annotated(self, path, name):
                return False
            def ret_sty(self, path, name):
                return _Ty()
            def _ret_kind_or_empty(self, path, name):
                return _Ty.kind
            def ret_ctype(self, gen, path, name):
                return 'int64_t'

        class _Gen:
            _tsolve = _Sol()
            _tsolve_on = True
            _current_filename = '/tmp/m.py'
            _tsolve_logged = {}
            _tsolve_ledger = []
            _mixed_return_bodies = set()

        gen = _Gen()
        body = []
        got = emit_funcs._adopt_solver_refinement(gen, 'f', 'm.f', 'MojoBoundMethod *')
        self.assertEqual(got, 'MojoBoundMethod *')
        self.assertEqual(gen._mixed_return_bodies, set())
        got = emit_funcs._adopt_solver_refinement(gen, 'f', 'm.f', 'MojoBoundMethod *', body=body)
        self.assertEqual(got, 'int64_t')
        self.assertIn(emit_funcs.gimple_exprtypes._nid(body), gen._mixed_return_bodies)


class MethodErasable(unittest.TestCase):
    """S3 `erased` for methods: a named method is erasable; a protocol dunder is erasable
    only where its operator lowering tags the result (`__getitem__`, see
    `emit_funcs._ERASABLE_DUNDERS`). The rest keep their measured pointer: an operator that
    reads the callee's measured type prints the word as an address (the corpus
    `classes/25_getitem_method.py`, before `__getitem__` was audited)."""

    def test_named_methods_and_getitem_are_erasable_other_dunders_are_not(self):
        from mojo.backend_gimple import emit_funcs
        self.assertTrue(emit_funcs.method_erasable('dequeue'))
        self.assertTrue(emit_funcs.method_erasable('push'))
        self.assertTrue(emit_funcs.method_erasable('__getitem__'))
        self.assertFalse(emit_funcs.method_erasable('__len__'))
        self.assertFalse(emit_funcs.method_erasable('__str__'))


class ErasedMethodAdoption(unittest.TestCase):
    """S3 `erased` for METHODS, across a module boundary (doc/TYPE_SOLVER.md).

    `Queue.dequeue` returns a str on one arm and a value from a list the solver cannot
    type on the other: the solver answers `dyn`, the backend measured `char *`. The
    definer returns the tagged word (its arms boxed by kind) and the importer, which
    calls the method through `q = a.Queue()`, must unbox and print it by its tag. Before
    the change the definer kept its pointer, so no `adopted` line exists; after it the
    ledger reads `adopted Queue.dequeue solver=dyn measured=char *`, with no `weak` or
    `conflict` line, and the program's output equals python's.
    """

    FILES = {
        'main.py': ('import a\n'
                    'q = a.Queue()\n'
                    'q.push("a")\n'
                    'q.push("b")\n'
                    'print(q.dequeue())\n'
                    'print(q.dequeue())\n'
                    'print(q.dequeue())\n'),
        'a.py': ('class Queue:\n'
                 '    def __init__(self):\n'
                 '        self.items = []\n'
                 '    def push(self, x):\n'
                 '        self.items.append(x)\n'
                 '    def dequeue(self):\n'
                 '        if not self.items:\n'
                 '            return "<empty>"\n'
                 '        return self.items.pop(0)\n'),
    }

    def test_erased_method_is_adopted_across_modules_and_output_matches_python(self):
        import subprocess
        import tempfile
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as d:
            for name, text in self.FILES.items():
                with open(os.path.join(d, name), 'w') as f:
                    f.write(text)
            expected = subprocess.run([sys.executable, 'main.py'], cwd=d,
                                      capture_output=True, text=True)
            ledger = os.path.join(d, 'ledger.txt')
            env = dict(os.environ, FIRE_TSOLVE_LEDGER=ledger)
            build = subprocess.run([sys.executable, os.path.join(here, 'fire.py'),
                                    'build', '-o', 'prog', 'main.py'],
                                   cwd=d, capture_output=True, text=True, env=env)
            self.assertEqual(build.returncode, 0, build.stderr[-800:])
            got = subprocess.run([os.path.join(d, 'prog')], capture_output=True, text=True)
            self.assertEqual(got.stdout, expected.stdout)
            self.assertEqual(got.returncode, 0)
            with open(ledger) as f:
                lines = f.read().splitlines()
        self.assertIn('adopted Queue.dequeue solver=dyn measured=char *', lines)
        self.assertEqual([ln for ln in lines if ln.startswith(('weak', 'conflict'))], [])


class ErasedGetitemAdoption(unittest.TestCase):
    """S3 `erased` for `__getitem__` (doc/TYPE_SOLVER.md, corpus `classes/25_getitem_method`).

    `Pair.__getitem__` returns a str on one arm and an int on the other: the solver answers
    `dyn`, the backend measured `char *`. The definer returns the tagged word, and the
    subscript read `p[0]` takes it as its ctype and is tagged, so `print` renders it by
    its kind. Before the change the read was cast to the measured pointer and printed as
    an address; after it the ledger reads `adopted Pair.__getitem__ solver=dyn measured=char *`
    and the output equals python's.
    """

    SOURCE = ('class Pair:\n'
              '    def __init__(self, first, second):\n'
              '        self.first = first\n'
              '        self.second = second\n'
              '    def __getitem__(self, index):\n'
              '        if index == 0:\n'
              '            return self.first\n'
              '        if index == 1:\n'
              '            return self.second\n'
              '        raise IndexError("pair index out of range")\n'
              'p = Pair("left", 2)\n'
              'print(p[0])\n'
              'print(p[1])\n'
              'print(p[0] == "left")\n'
              'try:\n'
              '    print(p[2])\n'
              'except IndexError:\n'
              '    print("caught")\n')

    def test_erased_getitem_is_adopted_and_output_matches_python(self):
        import subprocess
        import tempfile
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'main.py'), 'w') as f:
                f.write(self.SOURCE)
            expected = subprocess.run([sys.executable, 'main.py'], cwd=d,
                                      capture_output=True, text=True)
            ledger = os.path.join(d, 'ledger.txt')
            env = dict(os.environ, FIRE_TSOLVE_LEDGER=ledger)
            build = subprocess.run([sys.executable, os.path.join(here, 'fire.py'),
                                    'build', '-o', 'prog', 'main.py'],
                                   cwd=d, capture_output=True, text=True, env=env)
            self.assertEqual(build.returncode, 0, build.stderr[-800:])
            got = subprocess.run([os.path.join(d, 'prog')], capture_output=True, text=True)
            self.assertEqual(got.stdout, expected.stdout)
            self.assertEqual(got.returncode, 0)
            with open(ledger) as f:
                lines = f.read().splitlines()
        self.assertIn('adopted Pair.__getitem__ solver=dyn measured=char *', lines)
        self.assertEqual([ln for ln in lines if ln.startswith(('weak', 'conflict'))], [])


def main():
    # Auto-discovery, not a hand-kept class list: a list silently skips a newly
    # added class (the script run then passes while its tests never ran).
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if result.wasSuccessful() else 1


class _FakeGen:
    def _resolve_type(self, name):
        return name + ' *'


class SolvedParameters(unittest.TestCase):
    """S4: the solver answers every unannotated parameter from call-site and default flows."""

    def _sol(self, files):
        return _solve(files)

    def test_call_site_types_reach_parameters(self):
        sol = self._sol({'main': 'def f(a, b, c):\n    return a\nf("x", 1, [1.5])\n'})
        p = '/t/main.py'
        self.assertEqual([sol.param_sty(p, 'f', i).key for i in range(3)], ['str', 'int', 'list[float]'])
        g = _FakeGen()
        self.assertEqual([sol.param_ctype(g, p, 'f', i) for i in range(3)],
                         ['char *', 'int64_t', 'MojoList *'])

    def test_call_sites_in_another_module_join(self):
        sol = self._sol({'main': 'import b\ndef f(a):\n    return a\nf(1)\nb.go()\n',
                         'b': 'import main\ndef go():\n    main.f(2.5)\n'})
        self.assertEqual(sol.param_sty('/t/main.py', 'f', 0).key, 'float')   # int joined with float

    def test_unlike_kinds_are_the_boxed_word(self):
        sol = self._sol({'main': 'def f(a):\n    return a\nf("x")\nf([1])\n'})
        self.assertEqual(sol.param_sty('/t/main.py', 'f', 0).key, 'dyn')
        self.assertEqual(sol.param_ctype(_FakeGen(), '/t/main.py', 'f', 0), 'int64_t')

    def test_a_default_flows(self):
        sol = self._sol({'main': 'def f(a, s="d"):\n    return s\nf(1)\n'})
        self.assertEqual(sol.param_sty('/t/main.py', 'f', 1).key, 'str')

    def test_no_evidence_is_no_claim(self):
        sol = self._sol({'main': 'def f(a):\n    return a\n'})
        self.assertIsNone(sol.param_sty('/t/main.py', 'f', 0))
        self.assertEqual(sol.param_ctype(_FakeGen(), '/t/main.py', 'f', 0), '')

    def test_only_none_is_no_claim(self):
        sol = self._sol({'main': 'def f(a):\n    return 1\nf(None)\n'})
        self.assertEqual(sol.param_sty('/t/main.py', 'f', 0).key, 'none')
        self.assertEqual(sol.param_ctype(_FakeGen(), '/t/main.py', 'f', 0), '')

    def test_declared_parameters_are_not_claimed(self):
        sol = self._sol({'main': 'def f(a: int, *rest, **kw):\n    return a\nf(1, "x")\n'})
        p = '/t/main.py'
        for i in range(3):
            self.assertFalse(sol.param_claimable(p, 'f', i))
            self.assertIsNone(sol.param_sty(p, 'f', i))
            self.assertEqual(sol.param_ctype(_FakeGen(), p, 'f', i), '')

    def test_a_method_has_self_then_its_arguments(self):
        src = ('class C:\n    def m(self, x):\n        return x\n'
               'C().m("s")\n')
        sol = self._sol({'main': src})
        p = '/t/main.py'
        self.assertEqual(sol.param_names(p, 'C.m'), ['self', 'x'])
        self.assertEqual(sol.param_count(p, 'C.m'), 2)
        self.assertEqual(sol.param_ctype(_FakeGen(), p, 'C.m', 0), 'C *')
        self.assertEqual(sol.param_ctype(_FakeGen(), p, 'C.m', 1), 'char *')

    def test_unknown_function_and_index(self):
        sol = self._sol({'main': 'def f(a):\n    return a\n'})
        self.assertEqual(sol.param_count('/t/main.py', 'nope'), -1)
        self.assertEqual(sol.param_ctype(_FakeGen(), '/t/main.py', 'nope', 0), '')
        self.assertEqual(sol.param_ctype(_FakeGen(), '/t/main.py', 'f', 5), '')

    def test_solving_twice_gives_the_same_parameters(self):
        files = {'main': 'def f(a, b):\n    return a\nf(1, "x")\nf(2.0, "y")\n'}
        a, b = self._sol(files), self._sol(files)
        self.assertEqual([t.key for t in a.prog.vars], [t.key for t in b.prog.vars])


class SolvedFields(unittest.TestCase):
    """S5: field types come from `ClassSummary.fields`."""

    SRC = ('class Base:\n    def __init__(self, n):\n        self.n = n\n        self.name = "b"\n'
           'class Kid(Base):\n    def __init__(self):\n        Base.__init__(self, 3)\n'
           '        self.items = []\n        self.items.append(1.5)\n        self.nothing = None\n'
           '        self.other = Base(1)\n'
           'class Typed:\n    x: int\n    def __init__(self):\n        self.y = 2\n'
           'Kid()\nTyped()\n')

    def test_stores_decide_field_types(self):
        sol = _solve({'main': self.SRC})
        self.assertEqual(sol.field_sty('Kid', 'items').key, 'list[float]')
        self.assertEqual(sol.field_sty('Kid', 'other').key, 'struct:Base')
        g = _FakeGen()
        self.assertEqual(sol.field_ctype(g, 'Kid', 'items'), 'MojoList *')
        self.assertEqual(sol.field_ctype(g, 'Kid', 'other'), 'Base *')
        self.assertEqual(sol.field_ctype(g, 'Typed', 'y'), 'int64_t')

    def test_a_field_reaches_through_a_base(self):
        sol = _solve({'main': self.SRC})
        self.assertEqual(sol.field_sty('Kid', 'name').key, 'str')
        self.assertEqual(sol.field_ctype(_FakeGen(), 'Kid', 'name'), 'char *')
        self.assertEqual(sol.field_sty('Kid', 'n').key, 'int')   # Base.__init__(self, 3) and Base(1)

    def test_only_none_is_no_claim_and_annotations_are_not_claimed(self):
        sol = _solve({'main': self.SRC})
        self.assertEqual(sol.field_sty('Kid', 'nothing').key, 'none')
        self.assertEqual(sol.field_ctype(_FakeGen(), 'Kid', 'nothing'), '')
        self.assertIsNone(sol.field_sty('Typed', 'x'))
        self.assertEqual(sol.field_ctype(_FakeGen(), 'Typed', 'x'), '')

    def test_unknown_class_or_field_and_ambiguous_class(self):
        sol = _solve({'main': self.SRC})
        self.assertIsNone(sol.field_sty('Nope', 'x'))
        self.assertIsNone(sol.field_sty('Kid', 'nope'))
        sol = _solve({'main': 'import b\nclass K:\n    def __init__(self):\n        self.v = 1\nb.mk()\n',
                      'b': 'class K:\n    def __init__(self):\n        self.v = "s"\ndef mk():\n    return K()\n'})
        self.assertIsNone(sol.field_sty('K', 'v'))

    def test_field_names_in_declaration_order(self):
        sol = _solve({'main': self.SRC})
        self.assertEqual(sol.field_names('Kid'), ['items', 'nothing', 'other'])
        self.assertEqual(sol.field_names('Nope'), [])


class SolvedLocals(unittest.TestCase):
    """S6: `local_sty(fn, name)` answers a local from the flows that reach it."""

    SRC = ('def f(p):\n    a = 1\n    s = "x" + p\n    xs = [a, 2]\n    d = {"k": 1.5}\n'
           '    for i in xs:\n        a = i\n    m = None\n    m = s\n    mixed = 1\n    mixed = "s"\n'
           '    t: float = 1\n    return a\nf("y")\n'
           'class C:\n    def go(self):\n        loc = self\n        return loc\nC().go()\n')

    def test_scalar_and_container_locals(self):
        sol = _solve({'main': self.SRC})
        p = '/t/main.py'
        self.assertEqual(sol.local_sty(p, 'f', 'a').key, 'int')
        self.assertEqual(sol.local_sty(p, 'f', 's').key, 'str')
        self.assertEqual(sol.local_sty(p, 'f', 'xs').key, 'list[int]')
        self.assertEqual(sol.local_sty(p, 'f', 'd').key, 'dict[str, float]')
        self.assertEqual(sol.local_sty(p, 'f', 'i').key, 'int')
        self.assertEqual(sol.local_sty(p, 'f', 'm').key, 'str')        # none joined with a pointer
        self.assertEqual(sol.local_sty(p, 'f', 'mixed').key, 'dyn')    # only dyn stays boxed
        g = _FakeGen()
        self.assertEqual(sol.local_ctype(g, p, 'f', 'a'), 'int64_t')
        self.assertEqual(sol.local_ctype(g, p, 'f', 'd'), 'MojoDict *')
        self.assertEqual(sol.local_ctype(g, p, 'f', 'mixed'), 'int64_t')

    def test_an_annotated_local_answers_its_annotation(self):
        sol = _solve({'main': self.SRC})
        self.assertEqual(sol.local_sty('/t/main.py', 'f', 't').key, 'float')

    def test_parameters_are_not_locals(self):
        sol = _solve({'main': self.SRC})
        self.assertIsNone(sol.local_sty('/t/main.py', 'f', 'p'))
        self.assertEqual(sol.local_names('/t/main.py', 'f'),
                         ['a', 's', 'xs', 'd', 'i', 'm', 'mixed', 't'])

    def test_a_method_local_and_unknowns(self):
        sol = _solve({'main': self.SRC})
        p = '/t/main.py'
        self.assertEqual(sol.local_ctype(_FakeGen(), p, 'C.go', 'loc'), 'C *')
        self.assertIsNone(sol.local_sty(p, 'nope', 'x'))
        self.assertIsNone(sol.local_sty(p, 'f', 'nope'))
        self.assertEqual(sol.local_ctype(_FakeGen(), p, 'f', 'nope'), '')


class ParameterAndLayoutReports(unittest.TestCase):
    """S4/S5 shadow reports (`tools/tsolve_report.py --params` / `--fields`): the parsers, the
    per-parameter classification and a real solve of a file on disk."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tools'))
        import tsolve_report
        cls.r = tsolve_report

    def test_param_lists_drop_names_and_spell_pointers_one_way(self):
        r = self.r
        self.assertEqual(r.split_params('Queue * self, int64_t item'), ['Queue *', 'int64_t'])
        self.assertEqual(r.split_params('Queue *, int64_t'), ['Queue *', 'int64_t'])
        self.assertEqual(r.split_params('struct Node *n, char* s'), ['Node *', 'char *'])
        self.assertEqual(r.split_params('void'), [])
        self.assertIsNone(r.split_params('char *s, ...'))

    def test_backend_signatures_read_definitions_and_prototypes(self):
        text = ('void Queue_enqueue (Queue *, int64_t);\n'
                '__GIMPLE int64_t Queue_dequeue (Queue * self)\n{\n  x = f (a);\n}\n'
                'static char * helper_1b532c (char * s, _Bool b) {\n'
                'int64_t Int(...);\n')
        got = self.r.parse_backend_signatures_text(text)
        self.assertEqual(got, {'Queue_enqueue': 'Queue *;int64_t', 'Queue_dequeue': 'Queue *',
                               'helper_1b532c': 'char *;_Bool'})

    def test_a_signature_agrees_on_every_claimed_parameter_only(self):
        a = self.r.signature_agrees
        self.assertTrue(a('Queue *;int64_t', 'Queue *;int64_t'))
        self.assertTrue(a(';int64_t', 'char *;int64_t'))           # unclaimed agrees with anything
        self.assertFalse(a('Queue *;char *', 'Queue *;int64_t'))
        self.assertFalse(a('char *', 'char *;char *'))             # arity differs

    def test_classification_of_one_parameter(self):
        c = self.r.classify_param
        self.assertEqual(c('str', 'char *', 'char *'), 'match')
        self.assertEqual(c('str', 'char *', 'int64_t'), 'refined')
        self.assertEqual(c('struct', 'Node *', 'char *'), 'refined')
        self.assertEqual(c('dyn', 'int64_t', 'char *'), 'erased')
        self.assertEqual(c('float', 'double', 'char *'), 'conflict')
        self.assertEqual(c('list', 'MojoList *', 'MojoDict *'), 'conflict')

    def test_layouts_are_read_from_a_struct_typedef(self):
        text = ('typedef struct Node {\n  int64_t __mojo_type_id;\n  char * name;\n  Node * next;\n'
                '  _Bool ok;\n} Node;\n#define _MOJO_STUB_Node\n')
        self.assertEqual(self.r.parse_backend_layouts_text(text),
                         {'Node': {'__mojo_type_id': 'int64_t', 'name': 'char *', 'next': 'Node *', 'ok': '_Bool'}})

    def test_layout_comparison_counts_each_verdict(self):
        solver = {'A': {'x': ('char *', 'str'), 'y': ('Node *', 'struct'), 'z': ('int64_t', 'dyn'),
                        'w': ('double', 'float'), 'v': ('int64_t', 'int')}}
        backend = {'A': {'x': 'char *', 'y': 'int64_t', 'z': 'char *', 'w': 'char *'}}
        got = self.r.compare_layouts(solver, backend, False)
        self.assertEqual(got, {'match': 1, 'refined': 1, 'erased': 1, 'conflict': 1, 'missing': 1})

    def test_a_real_file_is_solved_into_signatures_and_layouts(self):
        import tempfile
        src = ('class Box:\n    def __init__(self, v):\n        self.v = v\n        self.tag = "t"\n'
               'def show(b, n):\n    return n\n'
               'show(Box("s"), 3)\n')
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'm.py')
            with open(path, 'w') as f:
                f.write(src)
            sigs = self.r.build_solver_signatures(path)
            lay = self.r.build_solver_layouts(path)
        by_name = {k[1]: v for k, v in sigs.items()}
        self.assertEqual(by_name['show'], 'Box *;int64_t')
        self.assertEqual(lay['Box']['tag'], ('char *', 'str'))
        self.assertEqual(lay['Box']['v'], ('char *', 'str'))

    def test_locals_are_the_declaration_block_of_a_definition(self):
        text = ('__GIMPLE int64_t f_d719e0 (char * p)\n{\n  int64_t a;\n  MojoList * xs;\n  int _t2;\n\nbb_2:\n'
                '  a = 1LL;\n}\n'
                'char * g (void)\n{\n  char * s;\n#line 3 "x.py"\n  s = 0;\n}\n')
        got = self.r.parse_backend_locals_text(text)
        self.assertEqual(got, {'f_d719e0': 'a=int64_t;xs=MojoList *;_t2=int', 'g': 's=char *'})

    def test_local_signatures_agree_on_every_claimed_local(self):
        a = self.r.locals_agree
        self.assertTrue(a('a=int64_t;s=char *', 'a=int64_t;s=char *;_t1=int'))
        self.assertFalse(a('a=int64_t;s=char *', 'a=int64_t;s=int64_t'))
        self.assertFalse(a('a=int64_t', 's=char *'))

    def test_a_captured_scalar_is_not_a_conflict(self):
        c = self.r.classify_param
        self.assertEqual(c('int', 'int64_t', 'int64_t *'), 'captured')
        self.assertEqual(c('func', 'int64_t', 'char *'), 'erased')
        self.assertEqual(c('int', 'int64_t', 'char *'), 'conflict')

    def test_a_real_file_is_solved_into_local_signatures(self):
        import tempfile
        src = 'def f(p):\n    a = 1\n    s = "x" + p\n    return s\nf("y")\n'
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'm.py')
            with open(path, 'w') as fh:
                fh.write(src)
            got = self.r.build_solver_locals(path)
        by_name = {k[1]: v for k, v in got.items()}
        self.assertEqual(by_name['f'], 'a=int64_t;s=char *')


class AdoptParameters(unittest.TestCase):
    """S4: behind FIRE_TSOLVE_PARAMS (default ON since 2026-12-21; `=0` is off) an unannotated parameter the backend boxed to
    the word takes the solver's pointer (`funcs_shared._solver_param_adoption`)."""

    class _Sol:
        def __init__(self, names, answer, kind='list'):
            self.names, self.answer, self.kind = names, answer, kind
        def knows(self, path, name):
            return name == 'f'
        def param_names(self, path, name):
            return self.names
        def param_ctype(self, gen, path, name, i):
            return self.answer
        def param_kind(self, path, name, i):
            return self.kind
        def path_of(self, name):
            return ''

    class _Gen:
        def __init__(self, sol):
            self._tsolve = sol
            self._current_filename = '/tmp/m.py'
            self._current_struct_name = ''
            self._tsolve_logged = {}
            self._tsolve_ledger = []
            self._local_struct_names = {'Node'}
            self._param_box_names = {}

    class _Fn:
        name = 'f'
        params = [('a', None), ('b', None)]

    def _adopt(self, answer, measured='int64_t', pname='b', flag='1', names=('a', 'b'), kind='list', box_names=None):
        from mojo.middle import funcs_shared
        gen = self._Gen(self._Sol(list(names), answer, kind))
        if box_names is not None:
            gen._param_box_names = box_names
        old = os.environ.get('FIRE_TSOLVE_PARAMS')
        os.environ['FIRE_TSOLVE_PARAMS'] = flag
        try:
            got = funcs_shared._solver_param_adoption(gen, pname, self._Fn, measured)
        finally:
            if old is None:
                del os.environ['FIRE_TSOLVE_PARAMS']
            else:
                os.environ['FIRE_TSOLVE_PARAMS'] = old
        return got, gen._tsolve_ledger

    def test_refines_boxed_word_and_logs_once(self):
        for want in ('char *', 'MojoList *'):
            got, ledger = self._adopt(want)
            self.assertEqual(got, want)
            self.assertEqual(ledger, ['adopted f#1 solver=' + want + ' measured=int64_t'])

    def test_bool_double_tuple_and_boxed_params_keep_the_word(self):
        # Measured exclusions (flags-on corpus runtime harness): a `double`
        # answer can be int-float promotion over mixed call sites
        # (`flow/13` printed 3.0 for 7 // 2), a `_Bool` answer meets
        # stage-5c call-arg boxing (`params/32`'s `show=False` read True),
        # a tuple-kind answer changes subscript readers (`params/35`), and
        # a stage-5c boxed parameter receives its arguments boxed by kind.
        for answer in ('_Bool', 'double'):
            got, ledger = self._adopt(answer)
            self.assertEqual(got, 'int64_t', answer)
            self.assertEqual(ledger, [])
        got, _ = self._adopt('MojoList *', kind='tuple')
        self.assertEqual(got, 'int64_t')
        got, _ = self._adopt('char *', box_names={'f': {'b'}})
        self.assertEqual(got, 'int64_t')
        got, _ = self._adopt('char *', box_names={'f': {'a'}})
        self.assertEqual(got, 'char *')

    def test_flag_off_is_the_measured_type(self):
        self.assertEqual(self._adopt('char *', flag='0')[0], 'int64_t')
        # only an explicit `0` turns it off: an empty value is the default, which is ON
        self.assertEqual(self._adopt('char *', flag='')[0], 'char *')

    def test_only_a_boxed_word_is_refined(self):
        self.assertEqual(self._adopt('char *', measured='MojoList *')[0], 'MojoList *')
        self.assertEqual(self._adopt('int64_t')[0], 'int64_t')
        self.assertEqual(self._adopt('')[0], 'int64_t')

    def test_other_function_keeps_measured(self):
        self.assertEqual(self._adopt('char *', pname='zz')[0], 'int64_t')
        self.assertEqual(self._adopt('char *', names=('a',))[0], 'int64_t')
        self.assertEqual(self._adopt('char *', names=('x', 'y'))[0], 'int64_t')

    SOURCE = ('def find(items, target):\n'
              '    for item in items:\n'
              '        if item == target:\n'
              '            return item\n'
              '    return None\n'
              'def main():\n'
              '    print(find([1, 2, 3], 2))\n'
              'main()\n')

    def _generate(self, flag):
        import gimple_codegen
        import tempfile
        old = os.environ.get('FIRE_TSOLVE_PARAMS')
        os.environ['FIRE_TSOLVE_PARAMS'] = '1' if flag else '0'  # default ON: off is explicit
        try:
            with tempfile.TemporaryDirectory() as d:
                src = os.path.join(d, 'main.py')
                with open(src, 'w') as f:
                    f.write(self.SOURCE)
                return gimple_codegen.compile_to_gimple_cached(self.SOURCE, do_imports=True, filename=src)
        finally:
            if old is None:
                os.environ.pop('FIRE_TSOLVE_PARAMS', None)
            else:
                os.environ['FIRE_TSOLVE_PARAMS'] = old

    @staticmethod
    def _find_params(code):
        import re
        m = re.search(r'^[A-Za-z_][\w \*]*\bfind_\w+ \(([^)]*)\)\s*\n\{', code, re.M)
        return m.group(1) if m else None

    def test_flag_changes_an_unannotated_parameter_ctype(self):
        off = self._find_params(self._generate(False))
        on = self._find_params(self._generate(True))
        self.assertIsNotNone(off)
        self.assertIsNotNone(on)
        self.assertNotEqual(off, on, 'FIRE_TSOLVE_PARAMS=1 left `find`\'s signature unchanged: ' + off)
        self.assertIn('MojoList *', on)
        self.assertIn('int64_t', off.split(',')[0])

    def test_flagged_program_builds_and_prints_what_python_prints(self):
        # The definition adopted `MojoList *` while the forward declaration
        # (the inferred-params arm of `_gmp_emit_func_prototypes`, which
        # bypasses `_param_ctype`) stayed `int64_t`: gcc rejected the pair
        # with "conflicting types for 'find_...'" (`min/none_print.py`,
        # `params/14` through the flags-on corpus harness). The prototype
        # now asks the same solver decision as the definition.
        import subprocess
        import tempfile
        import gimple_codegen
        from build_config import find_gcc
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as d:
            entry = os.path.join(d, 'main.py')
            with open(entry, 'w') as f:
                f.write(self.SOURCE)
            expected = subprocess.run([sys.executable, 'main.py'], cwd=d,
                                      capture_output=True, text=True)
            self.assertEqual(expected.returncode, 0, expected.stderr[-400:])

            def run():
                return gimple_codegen.compile_to_gimple(
                    self.SOURCE, do_imports=True, filename=entry)
            c_src = _with_flag('FIRE_TSOLVE_PARAMS', '1', run)
            self.assertRegex(c_src, r'int64_t find_\w+ \(MojoList \*, int64_t\);')
            c_file = os.path.join(d, 'case.c')
            exe = os.path.join(d, 'case.exe')
            with open(c_file, 'w') as f:
                f.write(c_src)
            runtime = os.path.join(here, 'runtime')
            cc = subprocess.run([find_gcc(), '-fgimple', '-I' + runtime, '-o', exe,
                                 c_file, os.path.join(runtime, 'fire_runtime.c'), '-lm'],
                                capture_output=True, text=True)
            self.assertEqual(cc.returncode, 0,
                             '\n'.join(ln for ln in cc.stderr.splitlines() if ' error:' in ln)[:800])
            got = subprocess.run([exe], capture_output=True, text=True)
        self.assertEqual(got.returncode, 0)
        self.assertEqual(got.stdout, expected.stdout)


def _with_flag(name, value, fn):
    """Run `fn()` with environment variable `name` set to `value` ('' unsets it)."""
    old = os.environ.get(name)
    if value:
        os.environ[name] = value
    elif name.startswith('FIRE_TSOLVE_') and name in ('FIRE_TSOLVE_PARAMS', 'FIRE_TSOLVE_FIELDS', 'FIRE_TSOLVE_LOCALS'):
        # The S4-S6 switches default ON (2026-12-21): "off" is an explicit `0`, not an absent variable.
        os.environ[name] = '0'
    else:
        os.environ.pop(name, None)
    try:
        return fn()
    finally:
        if old is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = old


class AdoptFieldsAndLocals(unittest.TestCase):
    """S5/S6: behind FIRE_TSOLVE_FIELDS / FIRE_TSOLVE_LOCALS (default ON since 2026-12-21; `=0` is off) a field or a local
    the backend boxed to the word takes the solver's pointer type
    (`funcs_shared._solver_field_adoption`, `_solver_local_adoption`)."""

    class _Sol:
        def __init__(self, answer):
            self.answer = answer
        def field_ctype(self, gen, cls, field):
            return self.answer if (cls, field) == ('Node', 'next') else ''
        def knows(self, path, name):
            return name == 'f'
        def param_names(self, path, name):
            return ['a']
        def local_names(self, path, name):
            return ['a', 'x', 'y']
        def local_ctype(self, gen, path, name, local):
            return {'x': self.answer, 'y': 'double', 'a': 'MojoList *'}[local]
        tuple_locals = ()
        def local_kind(self, path, name, local):
            return self.kinds.get(local, 'tuple' if local in self.tuple_locals else '')
        kinds = {}

        class _Cls:
            def __init__(self, path):
                self.path = path

        class prog:
            classes = {}

    class _Gen:
        def __init__(self, sol):
            self._tsolve = sol
            self._current_filename = '/tmp/m.py'
            self._current_struct_name = ''
            self._tsolve_logged = {}
            self._tsolve_ledger = []
            self._local_struct_names = {'Node'}

    class _Fn:
        name = 'f'
        params = [('a', None)]

    def _field(self, answer, measured='int64_t', flag='1', field='next'):
        from mojo.middle import funcs_shared
        gen = self._Gen(self._Sol(answer))
        got = _with_flag('FIRE_TSOLVE_FIELDS', flag,
                         lambda: funcs_shared._solver_field_adoption(gen, 'Node', field, measured))
        return got, gen._tsolve_ledger

    def _locals(self, types, answer='Node *', flag='1'):
        from mojo.middle import funcs_shared
        gen = self._Gen(self._Sol(answer))
        got = _with_flag('FIRE_TSOLVE_LOCALS', flag,
                         lambda: funcs_shared._solver_local_adoption(gen, self._Fn, types))
        return got, gen._tsolve_ledger

    def test_field_refined_to_a_pointer_and_logged_once(self):
        self._Sol.prog.classes = {'Node': self._Sol._Cls('/a.py')}
        got, ledger = self._field('Node *')
        self.assertEqual(got, 'Node *')
        self.assertEqual(ledger, ['adopted-field Node.next solver=Node * measured=int64_t'])

    def test_field_of_a_class_from_another_file_keeps_the_word(self):
        # `GimpleGen._tsolve: Solution`: another module's class has no qualifier in this unit.
        Sol = self._Sol
        Sol.prog.classes = {'Node': Sol._Cls('/a.py'), 'Other': Sol._Cls('/b.py')}
        self.assertEqual(self._field('Other *')[0], 'int64_t')
        self.assertEqual(self._field('Node *')[0], 'Node *')
        self.assertEqual(self._field('MojoList *')[0], 'MojoList *')
        self.assertEqual(self._field('char *')[0], 'char *')

    def test_field_flag_off_or_not_boxed_or_not_a_pointer_keeps_measured(self):
        self.assertEqual(self._field('Node *', flag='0')[0], 'int64_t')
        self.assertEqual(self._field('Node *', flag='')[0], 'int64_t')
        self.assertEqual(self._field('Node *', measured='char *')[0], 'char *')
        self.assertEqual(self._field('double')[0], 'int64_t')
        self.assertEqual(self._field('_Bool')[0], 'int64_t')
        self.assertEqual(self._field('Node *', field='other')[0], 'int64_t')

    def test_local_refined_only_when_boxed_and_a_pointer(self):
        got, ledger = self._locals({'a': 'int64_t', 'x': 'int64_t', 'y': 'int64_t', 'z': 'int64_t'})
        # `a` is a parameter (never a local), `y`'s answer is a double (not adopted), `z` is unknown to the solver.
        self.assertEqual(got, {'a': 'int64_t', 'x': 'Node *', 'y': 'int64_t', 'z': 'int64_t'})
        self.assertEqual(ledger, ['adopted-local f:x solver=Node * measured=int64_t'])

    def test_local_bound_to_none_keeps_the_word(self):
        # `parts, buf, in_str, depth = [], [], None, 0` then `in_str = c` (fire_compiler's
        # `_split_on_separators`): declared `char *` the None store casts the tagged box word to a
        # non-null pointer, `if in_str:` is true from the first character and the compiled parser
        # never split `a; b` again. Neither the tuple form nor the plain `x = None` form is adopted.
        from mojo.middle import funcs_shared
        from mojo.middle.module_parse import parse_module_source
        fn = parse_module_source(
            'def f(s):\n    parts, in_str, depth = [], None, 0\n    y = None\n    z = 1\n', 'x.py')[0]

        class _S(self._Sol):
            def local_names(self, path, name):
                return ['in_str', 'y', 'z']
            def local_ctype(self, gen, path, name, local):
                return 'char *'
            def param_names(self, path, name):
                return ['s']

        gen = self._Gen(_S('char *'))
        got = _with_flag('FIRE_TSOLVE_LOCALS', '1',
                         lambda: funcs_shared._solver_local_adoption(
                             gen, fn, {'in_str': 'int64_t', 'y': 'int64_t', 'z': 'int64_t'}))
        self.assertEqual(got, {'in_str': 'int64_t', 'y': 'int64_t', 'z': 'char *'})

    def test_foreign_class_pointer_local_keeps_the_word(self):
        # `sol = gen._tsolve` adopted `Solution *` in a unit that does not own `Solution`: every method
        # call was lowered to the bare `Solution_knows` (a stub). Only a class defined in this unit is adopted.
        from mojo.middle import funcs_shared
        gen = self._Gen(self._Sol('Foreign *'))
        got = _with_flag('FIRE_TSOLVE_LOCALS', '1',
                         lambda: funcs_shared._solver_local_adoption(gen, self._Fn, {'a': 'int64_t', 'x': 'int64_t'}))
        self.assertEqual(got['x'], 'int64_t')
        gen = self._Gen(self._Sol('MojoList *'))
        got = _with_flag('FIRE_TSOLVE_LOCALS', '1',
                         lambda: funcs_shared._solver_local_adoption(gen, self._Fn, {'a': 'int64_t', 'x': 'int64_t'}))
        self.assertEqual(got['x'], 'MojoList *')

    def test_container_kind_local_keeps_the_word(self):
        from mojo.middle import funcs_shared
        for kind in ('list', 'dict', 'set', 'tuple'):
            gen = self._Gen(self._Sol('Node *'))
            gen._tsolve.kinds = {'x': kind}
            got = _with_flag('FIRE_TSOLVE_LOCALS', '1',
                             lambda: funcs_shared._solver_local_adoption(gen, self._Fn, {'a': 'int64_t', 'x': 'int64_t'}))
            self.assertEqual(got['x'], 'int64_t', kind)
        gen = self._Gen(self._Sol('Node *'))
        gen._tsolve.kinds = {'x': 'struct'}
        got = _with_flag('FIRE_TSOLVE_LOCALS', '1',
                         lambda: funcs_shared._solver_local_adoption(gen, self._Fn, {'a': 'int64_t', 'x': 'int64_t'}))
        self.assertEqual(got['x'], 'Node *')

    def test_tuple_kind_local_keeps_the_word(self):
        # A runtime tuple lowers to `MojoList *`, but declaring the local that pointer changes its
        # subscript readers (`_lambda_param_names:_lp`, a `(pname, default)` pair): not adopted.
        gen = self._Gen(self._Sol('Node *'))
        gen._tsolve.tuple_locals = ('x',)
        from mojo.middle import funcs_shared
        got = _with_flag('FIRE_TSOLVE_LOCALS', '1',
                         lambda: funcs_shared._solver_local_adoption(gen, self._Fn, {'a': 'int64_t', 'x': 'int64_t'}))
        self.assertEqual(got, {'a': 'int64_t', 'x': 'int64_t'})
        self.assertEqual(gen._tsolve_ledger, [])

    def test_local_keeps_a_concrete_backend_type_and_flag_off(self):
        got, _ = self._locals({'x': 'char *'})
        self.assertEqual(got, {'x': 'char *'})
        got, ledger = self._locals({'x': 'int64_t'}, flag='')
        self.assertEqual(got, {'x': 'int64_t'})
        self.assertEqual(ledger, [])

    def test_local_of_a_function_with_other_parameters_is_not_read(self):
        class _Other:
            name = 'f'
            params = [('q', None)]
        from mojo.middle import funcs_shared
        gen = self._Gen(self._Sol('Node *'))
        got = _with_flag('FIRE_TSOLVE_LOCALS', '1',
                         lambda: funcs_shared._solver_local_adoption(gen, _Other, {'x': 'int64_t'}))
        self.assertEqual(got, {'x': 'int64_t'})

    SOURCE = ('class Node:\n'
              '    def __init__(self, v):\n'
              '        self.v = v\n'
              '        self.next = None\n'
              '    def link(self, other):\n'
              '        self.next = other\n'
              'def total(n):\n'
              '    s = 0\n'
              '    cur = n\n'
              '    while cur:\n'
              '        s = s + cur.v\n'
              '        cur = cur.next\n'
              '    return s\n'
              'a = Node(1)\n'
              'a.link(Node(2))\n'
              'print(total(a))\n')

    def _generate(self, fields, locals_):
        import gimple_codegen
        import tempfile

        def run():
            with tempfile.TemporaryDirectory() as d:
                src = os.path.join(d, 'main.py')
                with open(src, 'w') as f:
                    f.write(self.SOURCE)
                return gimple_codegen.compile_to_gimple_cached(
                    self.SOURCE, do_imports=True, filename=src).replace(d, '<TMP>')
        return _with_flag('FIRE_TSOLVE_FIELDS', fields, lambda: _with_flag('FIRE_TSOLVE_LOCALS', locals_, run))

    @staticmethod
    def _field_line(code):
        import re
        m = re.search(r'^typedef struct Node \{\n(.*?)^\} Node;', code, re.M | re.S)
        return m.group(1) if m else ''

    @staticmethod
    def _local_decl(code):
        import re
        m = re.search(r'^[^\n]*\btotal_\w+ \([^)]*\)\s*\n\{\n(.*?)\n\n', code, re.M | re.S)
        return m.group(1) if m else ''

    def test_field_flag_changes_a_field_ctype_and_default_is_byte_identical(self):
        base = self._generate('', '')
        self.assertEqual(base, self._generate('0', '0'))
        self.assertEqual(base, self._generate('', ''))
        on = self._generate('1', '')
        self.assertIn('int64_t next;', self._field_line(base))
        self.assertIn('Node * next;', self._field_line(on).replace('Node *next;', 'Node * next;'))

    def test_local_flag_changes_a_local_ctype_and_default_is_byte_identical(self):
        # PARAMS pinned off for both generations: with S4 on, `cur = n`
        # infers `Node *` from the adopted parameter type alone — the locals
        # flag's own effect is only visible with S4 held off.
        def gen(locals_):
            return _with_flag('FIRE_TSOLVE_PARAMS', '0',
                              lambda: self._generate('', locals_))
        base = gen('')
        on = gen('1')
        self.assertNotEqual(base, on)
        self.assertRegex(self._local_decl(on), r'Node \*\s*cur;')
        self.assertNotRegex(self._local_decl(base), r'Node \*\s*cur;')

    def test_flags_are_part_of_the_compile_key(self):
        import cas
        keys = set()
        for f, l in (('', ''), ('1', ''), ('', '1'), ('1', '1')):
            keys.add(_with_flag('FIRE_TSOLVE_FIELDS', f, lambda: _with_flag(
                'FIRE_TSOLVE_LOCALS', l, lambda: cas._tsolve_params_key())))
        self.assertEqual(len(keys), 4)


class AdoptCrossModule(unittest.TestCase):
    """S4/S5/S6 across a module boundary (doc/TYPE_SOLVER.md, Status
    2026-12-12 items (2)/(3): the importer side of another module's METHOD was
    not wired, and S5's fields were read by every importer's layout with only a
    single-file corpus to see them).

    Measured on a two-module Node probe before the fix: the ledger read
    `adopted Node.sum_two#1 solver=Node *` (the definer's Pass 2b-bis table
    adopted) while BOTH the emitted definition and its prototype stayed
    `int64_t start` — the registration loop that fills `func_param_types`
    called `_param_ctype` with no struct context, so `_gen_struct_method`'s
    hardcoded-params arm read the struct-less word; and on the importer side
    every signature pass answered at its own file, where `Node.sum_two` is not
    defined. The fix names the class in that loop (and asks the solver for the
    usage-inferred arm too) and lets the adoption fall back to the unique
    defining path (`Solution.path_of`). These rows pin all three adoptions —
    method parameter, field, and locals in both modules — on the definition,
    the prototype and the running binary.
    """

    A_SRC = ('class Node:\n'
             '    def __init__(self, v):\n'
             '        self.v = v\n'
             '        self.next = None\n'
             '    def link(self, other):\n'
             '        self.next = other\n'
             '    def find_in(self, items, target):\n'
             '        for item in items:\n'
             '            if item == target:\n'
             '                return item\n'
             '        return None\n'
             '    def sum_two(self, start):\n'
             '        cur = start\n'
             '        s = cur.v\n'
             '        cur = cur.next\n'
             '        s = s + cur.v\n'
             '        return s\n'
             '    def chain_total(self):\n'
             '        s = 0\n'
             '        cur = self.next\n'
             '        while cur:\n'
             '            s = s + cur.v\n'
             '            cur = cur.next\n'
             '        return s\n')
    MAIN_SRC = ('import a\n'
                'def total(n):\n'
                '    s = 0\n'
                '    cur = n\n'
                '    while cur:\n'
                '        s = s + cur.v\n'
                '        cur = cur.next\n'
                '    return s\n'
                'head = a.Node(1)\n'
                'head.link(a.Node(2))\n'
                'print(total(head))\n'
                'print(head.find_in([10, 20], 20))\n'
                'print(head.next.v)\n'
                'print(head.sum_two(head))\n'
                'print(head.chain_total())\n')

    # -- the unique-definer lookup, on a real solve -------------------------
    def test_path_of_answers_the_defining_file_and_only_that_file(self):
        sol = _solve({'main': self.MAIN_SRC, 'a': self.A_SRC})
        self.assertEqual(sol.path_of('Node.sum_two'), '/t/a.py')
        self.assertEqual(sol.path_of('Node.link'), '/t/a.py')
        self.assertEqual(sol.path_of('total'), '/t/main.py')
        self.assertEqual(sol.path_of('nope'), '')
        # A second file defining the same `Node.sum_two` makes the name
        # ambiguous: neither file may be attributed.
        b_src = ('class Node:\n'
                 '    def sum_two(self, start):\n'
                 '        return start.v\n')
        sol2 = _solve({'main': 'import a\nimport b\n', 'a': self.A_SRC, 'b': b_src})
        self.assertEqual(sol2.path_of('Node.sum_two'), '')

    # -- the adoption decision from the importer's side ---------------------
    class _Sol:
        def knows(self, path, name):
            return path == '/t/a.py' and name in ('Node.sum_two', 'sum_two')
        def param_names(self, path, name):
            return ['self', 'start']
        def param_ctype(self, gen, path, name, i):
            return 'Node *' if path == '/t/a.py' else ''
        def param_kind(self, path, name, i):
            return 'struct'
        def path_of(self, name):
            return '/t/a.py' if name in ('Node.sum_two', 'sum_two') else ''

    class _Gen:
        def __init__(self, sol):
            self._tsolve = sol
            self._current_filename = '/t/main.py'   # the IMPORTER's file
            self._current_struct_name = ''
            self._tsolve_param_struct = 'Node'
            self._tsolve_logged = {}
            self._tsolve_ledger = []

    class _Fn:
        name = 'sum_two'
        params = [('self', None), ('start', None)]

    def _adopt(self, sol, flag='1', struct='Node'):
        from mojo.middle import funcs_shared
        gen = self._Gen(sol)
        gen._tsolve_param_struct = struct
        got = _with_flag('FIRE_TSOLVE_PARAMS', flag,
                         lambda: funcs_shared._solver_param_adoption(
                             gen, 'start', self._Fn, 'int64_t', struct))
        return got, gen._tsolve_ledger

    def test_importer_adopts_by_the_unique_defining_path(self):
        got, ledger = self._adopt(self._Sol())
        self.assertEqual(got, 'Node *')
        self.assertEqual(ledger, ['adopted Node.sum_two#1 solver=Node * measured=int64_t'])

    def test_bare_name_fallback_and_flag_off_and_ambiguous(self):
        # No struct hint: the bare name is unique in the closure, so it answers.
        got, _ = self._adopt(self._Sol(), struct='')
        self.assertEqual(got, 'Node *')
        self.assertEqual(self._adopt(self._Sol(), flag='0')[0], 'int64_t')

        class _Ambig(self._Sol):
            def path_of(self, name):
                return ''
            def knows(self, path, name):
                return False
        self.assertEqual(self._adopt(_Ambig())[0], 'int64_t')

    # -- generated C: definition, prototype, layout, locals -----------------
    def _generate(self, params, fields, locals_):
        import gimple_codegen
        import tempfile

        def run():
            with tempfile.TemporaryDirectory() as d:
                with open(os.path.join(d, 'a.py'), 'w') as f:
                    f.write(self.A_SRC)
                src = os.path.join(d, 'main.py')
                with open(src, 'w') as f:
                    f.write(self.MAIN_SRC)
                return gimple_codegen.compile_to_gimple_cached(
                    self.MAIN_SRC, do_imports=True, filename=src)
        return _with_flag('FIRE_TSOLVE_PARAMS', params,
                          lambda: _with_flag('FIRE_TSOLVE_FIELDS', fields,
                                             lambda: _with_flag('FIRE_TSOLVE_LOCALS', locals_, run)))

    def test_flags_adopt_method_params_field_and_locals_across_modules(self):
        off = self._generate('', '', '')
        on = self._generate('1', '1', '1')
        # Method parameters: definition AND prototype take the solver's pointer.
        for pat in (r'a_Node_sum_two \(Node \* self, Node \* start\)',
                    r'a_Node_sum_two \(Node \*, Node \*\);',
                    r'a_Node_mojo_link \(Node \* self, Node \* other\)',
                    r'a_Node_mojo_link \(Node \*, Node \*\);'):
            self.assertRegex(on, pat)
        for pat in (r'a_Node_sum_two \(Node \* self, int64_t start\)',
                    r'a_Node_sum_two \(Node \*, int64_t\);',
                    r'a_Node_mojo_link \(Node \* self, int64_t other\)',
                    r'a_Node_mojo_link \(Node \*, int64_t\);'):
            self.assertNotRegex(on, pat)
        self.assertIn('a_Node_sum_two (Node *, int64_t);', off)
        # The field, read by the importer's layout in the same unit.
        self.assertIn('int64_t next;', off)
        self.assertIn('Node * next;', on.replace('Node *next;', 'Node * next;'))
        # A local in the definer's method and in the importer's free function.
        self.assertRegex(on, r'Node \*\s*cur;')
        self.assertNotRegex(off, r'Node \*\s*cur;')

    def test_flagged_program_builds_and_prints_what_python_prints(self):
        import subprocess
        import tempfile
        import gimple_codegen
        from build_config import find_gcc
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'a.py'), 'w') as f:
                f.write(self.A_SRC)
            entry = os.path.join(d, 'main.py')
            with open(entry, 'w') as f:
                f.write(self.MAIN_SRC)
            expected = subprocess.run([sys.executable, 'main.py'], cwd=d,
                                      capture_output=True, text=True)
            self.assertEqual(expected.returncode, 0, expected.stderr[-400:])

            def run():
                return gimple_codegen.compile_to_gimple(
                    self.MAIN_SRC, do_imports=True, filename=entry)
            c_src = _with_flag('FIRE_TSOLVE_PARAMS', '1',
                                lambda: _with_flag('FIRE_TSOLVE_FIELDS', '1',
                                                   lambda: _with_flag('FIRE_TSOLVE_LOCALS', '1', run)))
            c_file = os.path.join(d, 'case.c')
            exe = os.path.join(d, 'case.exe')
            with open(c_file, 'w') as f:
                f.write(c_src)
            runtime = os.path.join(here, 'runtime')
            cc = subprocess.run([find_gcc(), '-fgimple', '-I' + runtime, '-o', exe,
                                 c_file, os.path.join(runtime, 'fire_runtime.c'), '-lm'],
                                capture_output=True, text=True)
            self.assertEqual(cc.returncode, 0,
                             '\n'.join(ln for ln in cc.stderr.splitlines() if ' error:' in ln)[:800])
            got = subprocess.run([exe], capture_output=True, text=True)
        self.assertEqual(got.returncode, 0)
        self.assertEqual(got.stdout, expected.stdout)


class AdoptLoopLocals(unittest.TestCase):
    """S6 loop targets (doc/TYPE_SOLVER.md, Status 2026-12-14): a `for`
    target is not in the inferred-locals dict `_solver_local_adoption`
    post-processes, so its declaration came from the loop emitter's element
    type — `int64_t` whenever nothing recorded the iterable's element type
    (the `--locals` report's REFINED rows `params/15`/`params/23`: dict-key
    loops over `sorted(d.keys())`). `_gen_for_list` now asks
    `_solver_loop_target_ctype` before declaring a plain-loop target whose
    element type is unknown, and seeds the answer as the iterable's element
    type so the declaration and the read accessor agree."""

    class _Sol:
        def __init__(self, names):
            self.names = names

        def knows(self, path, name):
            return name == 'show'

        def param_names(self, path, name):
            return self.names

        def local_ctype(self, gen, path, name, local):
            return 'char *' if local == 'k' else ''

        tuple_locals = ()

        def local_kind(self, path, name, local):
            return self.kinds.get(local, 'tuple' if local in self.tuple_locals else '')
        kinds = {}

        def path_of(self, name):
            return ''

    class _Gen:
        def __init__(self, sol):
            self._tsolve = sol
            self._current_filename = '/tmp/m.py'
            self._current_struct_name = ''
            self._tsolve_logged = {}
            self._tsolve_ledger = []
            self._local_struct_names = {'Node'}

    class _Fn:
        name = 'show'
        params = [('table', None)]

    def _loop(self, varname='k', flag='1', names=('table',)):
        from mojo.middle import funcs_shared
        gen = self._Gen(self._Sol(list(names)))
        gen._current_func_node = self._Fn
        got = _with_flag('FIRE_TSOLVE_LOCALS', flag,
                         lambda: funcs_shared._solver_loop_target_ctype(gen, varname))
        return got, gen._tsolve_ledger

    def test_loop_target_refined_to_a_pointer_and_logged_once(self):
        got, ledger = self._loop()
        self.assertEqual(got, 'char *')
        self.assertEqual(ledger, ['adopted-loop show:k solver=char * measured=int64_t'])
        got, ledger = self._loop()
        self.assertEqual(got, 'char *')

    def test_tuple_kind_loop_target_keeps_the_word(self):
        from mojo.middle import funcs_shared
        gen = self._Gen(self._Sol(['table']))
        gen._tsolve.tuple_locals = ('k',)
        gen._current_func_node = self._Fn
        got = _with_flag('FIRE_TSOLVE_LOCALS', '1',
                         lambda: funcs_shared._solver_loop_target_ctype(gen, 'k'))
        self.assertEqual(got, '')
        self.assertEqual(gen._tsolve_ledger, [])

    def test_flag_off_a_parameter_and_other_parameters_keep_the_word(self):
        self.assertEqual(self._loop(flag='')[0], '')
        self.assertEqual(self._loop(flag='0')[0], '')
        self.assertEqual(self._loop(varname='table')[0], '')
        self.assertEqual(self._loop(names=('other',))[0], '')
        self.assertEqual(self._loop(varname='zz')[0], '')

    SOURCE = ('def show(table):\n'
              '    keys = sorted(table.keys())\n'
              '    for k in keys:\n'
              '        print(k)\n'
              '    return len(keys)\n'
              'def total(table):\n'
              '    s = 0\n'
              '    for k in sorted(table.keys()):\n'
              '        s = s + table[k]\n'
              '    return s\n'
              'def main():\n'
              '    print(show({"b": "bee", "a": "ay"}))\n'
              '    print(total({"x": 3, "y": -1}))\n'
              'main()\n')

    def _generate(self, flag):
        import gimple_codegen
        import tempfile

        def run():
            with tempfile.TemporaryDirectory() as d:
                src = os.path.join(d, 'main.py')
                with open(src, 'w') as f:
                    f.write(self.SOURCE)
                return gimple_codegen.compile_to_gimple_cached(
                    self.SOURCE, do_imports=True, filename=src)
        return _with_flag('FIRE_TSOLVE_LOCALS', flag, run)

    def test_flag_declares_dict_key_loop_targets_char_star(self):
        off = self._generate('')
        on = self._generate('1')
        self.assertIn('int64_t k;', off)
        self.assertNotIn('char * k;', off)
        # Both loop shapes: over the `keys` local and inline over the call.
        self.assertGreaterEqual(on.count('char * k;'), 2)
        self.assertNotIn('int64_t k;', on)

    def test_flagged_program_builds_and_prints_what_python_prints(self):
        import subprocess
        import tempfile
        import gimple_codegen
        from build_config import find_gcc
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as d:
            entry = os.path.join(d, 'main.py')
            with open(entry, 'w') as f:
                f.write(self.SOURCE)
            expected = subprocess.run([sys.executable, 'main.py'], cwd=d,
                                      capture_output=True, text=True)
            self.assertEqual(expected.returncode, 0, expected.stderr[-400:])

            def run():
                return gimple_codegen.compile_to_gimple(
                    self.SOURCE, do_imports=True, filename=entry)
            c_src = _with_flag('FIRE_TSOLVE_LOCALS', '1', run)
            c_file = os.path.join(d, 'case.c')
            exe = os.path.join(d, 'case.exe')
            with open(c_file, 'w') as f:
                f.write(c_src)
            runtime = os.path.join(here, 'runtime')
            cc = subprocess.run([find_gcc(), '-fgimple', '-I' + runtime, '-o', exe,
                                 c_file, os.path.join(runtime, 'fire_runtime.c'), '-lm'],
                                capture_output=True, text=True)
            self.assertEqual(cc.returncode, 0,
                             '\n'.join(ln for ln in cc.stderr.splitlines() if ' error:' in ln)[:800])
            got = subprocess.run([exe], capture_output=True, text=True)
        self.assertEqual(got.returncode, 0)
        self.assertEqual(got.stdout, expected.stdout)


def _exact(files, root='main'):
    from mojo.tsolve.exact import solve_exact
    return solve_exact('/t/' + root + '.py', _parse(files[root]), _Files(files))


class ExactNumbers(unittest.TestCase):
    """`mojo/tsolve/exact.py`: a slot is `float` only when every value it can hold is one."""

    BOX = ('class Box:\n    def __init__(self, w):\n        self.w = w\n'
           '    def get(self):\n        return self.w\n')

    def _fields(self, main):
        solved = _exact({'main': 'from box import Box\n' + main, 'box': self.BOX})
        return solved.field_kinds([c for c in solved.class_list if c.name == 'Box'][0])

    def test_a_float_from_another_file(self):
        self.assertEqual(self._fields('Box(1.5).get()\n'), {'w': 'float'})

    def test_an_int_beside_it_is_not_a_float(self):
        self.assertEqual(self._fields('Box(1.5)\nBox(3)\n'), {'w': 'num'})

    def test_a_store_through_an_unknown_receiver_counts(self):
        self.assertNotEqual(
            self._fields('def f(b):\n    b.w = "s"\nBox(1.5)\n').get('w'), 'float')

    def test_a_class_that_escapes_is_open(self):
        self.assertNotEqual(
            self._fields('def f(k, v):\n    return k(v)\nBox(1.5)\nf(Box, "s")\n').get('w'),
            'float')

    def _dataclass_fields(self, body):
        src = ('from dataclasses import dataclass\n'
               '@dataclass\n'
               'class D:\n'
               '    x: int\n'
               '    y: float = 2\n' + body)
        solved = _exact({'main': src})
        return solved.field_kinds([c for c in solved.class_list if c.name == 'D'][0])

    def test_a_dataclass_float_field_with_an_int_default_is_num(self):
        self.assertEqual(self._dataclass_fields('D(1)\n'), {'y': 'num'})

    def test_a_dataclass_float_field_with_a_float_default_is_float(self):
        solved = _exact({'main': 'from dataclasses import dataclass\n'
                                 '@dataclass\n'
                                 'class D:\n'
                                 '    x: int\n'
                                 '    y: float = 2.5\n'
                                 'D(1)\n'})
        kinds = solved.field_kinds([c for c in solved.class_list if c.name == 'D'][0])
        self.assertEqual(kinds, {'y': 'float'})

    def test_a_dataclass_float_field_given_an_int_by_the_constructor_is_num(self):
        solved = _exact({'main': 'from dataclasses import dataclass\n'
                                 '@dataclass\n'
                                 'class D:\n'
                                 '    x: int\n'
                                 '    y: float = 2.5\n'
                                 'D(1, 2)\n'})
        kinds = solved.field_kinds([c for c in solved.class_list if c.name == 'D'][0])
        self.assertEqual(kinds, {'y': 'num'})


if __name__ == '__main__':
    sys.exit(main())
