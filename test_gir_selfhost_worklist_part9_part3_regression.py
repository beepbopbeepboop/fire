#!/usr/bin/env python3
"""Regression test for GIR self-host worklist part 9 part 3: the parameter-container
contract must read its tables by MEMBERSHIP, never by `.get()` plus a truthiness or
`None` test.

Why this is a real defect on the self-hosted path: the backend records a dict's value
type from its stores, and a one-arg `dict.get(k)` miss is then lowered to that type's
absent value (a NULL `MojoList *`, a 0 word). Where the value type is NOT recorded --
every table built as `getattr(self, '_x', None) or {}`, i.e. every table the container
contract passes around as a local -- the same miss lowers to the shared None box. A
guard written `if not x:` or `if x is None:` then asks two different questions on the
two paths, and the next `.get()` in a chain runs on that miss word. "Is the key
present, then index" is the one spelling whose answer is the same on both paths; the
module already follows it in `_gmh_resolve_param_containers`, `_gmh_trace_lookup` and
`_inferred_param_entry`.

These tests drive the real functions with a table whose `.get()` REFUSES to run, so a
reader that goes back to `.get()` fails here rather than only on a self-host build.
Covered readers: `funcs_shared._callsite_container_ctype` (step 5),
`funcs_shared.param_binding_ctype` and `module_gen._gmh_reconcile_param_container_kinds`
(step 4), `module_gen._gmh_is_noncontainer_arg` (step 2),
`module_gen._gmh_refuse_mixed_container_params` (the demotion on the resolved
contract), and `module_gen._gmi_module_qualified_callee` (the module-qualified
branch of the collection loop that feeds every step above).

Run: python3 tools/memslot.py --gb 8 --label gir9p3reg -- python3 -m unittest \\
         test_gir_selfhost_worklist_part9_part3_regression
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from mojo.middle import funcs_shared  # noqa: E402
from mojo.backend_gimple import module_gen  # noqa: E402
from fire_compiler import CallExpr, IdentExpr, MemberExpr  # noqa: E402


class _Table(dict):
    """A parameter table that refuses `.get()`.

    `.get()` on an untyped table is exactly the self-host hazard: its miss is not
    necessarily Python's `None`, and a reader cannot tell which word it got. The
    contract's readers must ask `key in table` and index a hit instead.
    """

    def get(self, *args, **kwargs):
        raise AssertionError(
            'the parameter-container chain must not use .get() on an untyped '
            'table: test `key in table` and index a hit instead (see '
            'funcs_shared._callsite_container_ctype)')


class _Gen:
    def __init__(self, tables):
        self._param_container_types = tables


class _Owner:
    def __init__(self, confident):
        self._confident_scalar_locals = confident


class _Arg:
    def __init__(self, name):
        self.name = name


class CallsiteContainerCtype(unittest.TestCase):
    """`funcs_shared._callsite_container_ctype` -- step 5 of the chain, the answer
    `_param_ctype` and `param_binding_ctype` both read at the signature default."""

    def test_unanimous_container_is_returned(self):
        gen = _Gen(_Table({'digits': {'acc': 'MojoList *'}}))
        self.assertEqual(
            funcs_shared._callsite_container_ctype(gen, 'digits', 'acc'),
            'MojoList *')

    def test_dict_and_set_kinds_are_returned_unchanged(self):
        gen = _Gen(_Table({'f': {'d': 'MojoDict *', 's': 'MojoSet *'}}))
        self.assertEqual(funcs_shared._callsite_container_ctype(gen, 'f', 'd'),
                         'MojoDict *')
        self.assertEqual(funcs_shared._callsite_container_ctype(gen, 'f', 's'),
                         'MojoSet *')

    def test_missing_callee_is_absent_evidence(self):
        gen = _Gen(_Table({'other': {'items': 'MojoList *'}}))
        self.assertIsNone(
            funcs_shared._callsite_container_ctype(gen, 'digits', 'acc'))

    def test_missing_param_is_absent_evidence(self):
        gen = _Gen(_Table({'digits': {'acc': 'MojoList *'}}))
        self.assertIsNone(
            funcs_shared._callsite_container_ctype(gen, 'digits', 'n'))

    def test_disagreement_marker_is_not_a_container(self):
        # `''` is what `_gmh_resolve_param_containers` records for call sites
        # that disagree; it is not a container kind and must answer `None`.
        gen = _Gen(_Table({'f': {'x': ''}}))
        self.assertIsNone(funcs_shared._callsite_container_ctype(gen, 'f', 'x'))

    def test_absent_table_attribute_is_absent_evidence(self):
        class _Bare:
            pass

        self.assertIsNone(
            funcs_shared._callsite_container_ctype(_Bare(), 'digits', 'acc'))


class NoncontainerArg(unittest.TestCase):
    """`module_gen._gmh_is_noncontainer_arg` -- step 2 of the chain. A list
    argument (the shape params/21 and funcs/32 both pass) is never counted."""

    def test_container_typed_argument_is_never_a_noncontainer(self):
        owner = _Owner(_Table({'digits': {'acc'}}))
        # A `ListExpr` reaches this function with the scalar walk's `void *`.
        self.assertFalse(module_gen._gmh_is_noncontainer_arg(
            owner, _Arg('acc'), 'digits', 'void *'))

    def test_a_proven_scalar_argument_is_a_noncontainer(self):
        owner = _Owner(_Table({'digits': {'acc'}}))
        self.assertTrue(module_gen._gmh_is_noncontainer_arg(
            owner, _Arg('acc'), 'digits', 'int64_t'))

    def test_a_name_not_proved_scalar_is_not_a_noncontainer(self):
        owner = _Owner(_Table({'digits': {'n'}}))
        self.assertFalse(module_gen._gmh_is_noncontainer_arg(
            owner, _Arg('acc'), 'digits', 'int64_t'))

    def test_a_caller_with_no_entry_is_not_a_noncontainer(self):
        owner = _Owner(_Table({'other': {'acc'}}))
        self.assertFalse(module_gen._gmh_is_noncontainer_arg(
            owner, _Arg('acc'), 'digits', 'int64_t'))

    def test_an_absent_proof_table_is_not_a_noncontainer(self):
        class _Bare:
            pass

        self.assertFalse(module_gen._gmh_is_noncontainer_arg(
            _Bare(), _Arg('acc'), 'digits', 'int64_t'))


class _Tables:
    """An owner/gen carrying parameter tables as attributes (the shape
    `module_gen`'s reconcile and demotion passes and `funcs_shared`'s
    binding estimator read)."""

    def __init__(self, **tables):
        for _k, _v in tables.items():
            setattr(self, _k, _v)


class ParamBindingCtype(unittest.TestCase):
    """`funcs_shared.param_binding_ctype` -- step 4 of the chain, first
    estimator. It read `_inferred_var_types` through
    `getattr(...) or {}` and a chained TWO-ARG then ONE-ARG `.get()`:
    `(getattr(gen, '_inferred_var_types', None) or {}).get(fn, {}).get(p)`.
    The outer table's value type is unrecorded (a local over `getattr`),
    so a miss has no single spelling across the two paths, and the inner
    `.get(p)` then runs on whatever the miss produced."""

    def _gen(self, var_types, container_types):
        return _Tables(_inferred_var_types=_Table(var_types),
                       _param_container_types=_Table(container_types))

    def test_binding_container_wins_over_usage(self):
        gen = self._gen({'digits': {'acc': 'MojoSet *'}},
                        {'digits': {'acc': 'MojoList *'}})
        self.assertEqual(
            funcs_shared.param_binding_ctype(gen, 'digits', 'acc', 'MojoList *'),
            'MojoSet *')

    def test_agreeing_binding_and_callsite_keep_the_usage_answer(self):
        gen = self._gen({'digits': {'acc': 'MojoList *'}},
                        {'digits': {'acc': 'MojoList *'}})
        self.assertEqual(
            funcs_shared.param_binding_ctype(gen, 'digits', 'acc', 'MojoList *'),
            'MojoList *')

    def test_callsite_container_wins_when_binding_agrees_with_usage(self):
        gen = self._gen({'digits': {'acc': 'MojoList *'}},
                        {'digits': {'acc': 'MojoSet *'}})
        self.assertEqual(
            funcs_shared.param_binding_ctype(gen, 'digits', 'acc', 'MojoList *'),
            'MojoSet *')

    def test_missing_callee_in_var_types_falls_to_callsite(self):
        gen = self._gen({'other': {'acc': 'MojoSet *'}},
                        {'digits': {'acc': 'MojoSet *'}})
        self.assertEqual(
            funcs_shared.param_binding_ctype(gen, 'digits', 'acc', 'MojoList *'),
            'MojoSet *')

    def test_missing_param_in_var_types_keeps_usage(self):
        gen = self._gen({'digits': {'n': 'int64_t'}}, {})
        self.assertEqual(
            funcs_shared.param_binding_ctype(gen, 'digits', 'acc', 'MojoList *'),
            'MojoList *')

    def test_missing_everywhere_keeps_usage(self):
        gen = self._gen({'other': {'x': 'MojoSet *'}}, {'other': {'x': 'MojoSet *'}})
        self.assertEqual(
            funcs_shared.param_binding_ctype(gen, 'digits', 'acc', 'MojoList *'),
            'MojoList *')

    def test_non_container_binding_keeps_usage(self):
        gen = self._gen({'digits': {'acc': 'int64_t'}}, {})
        self.assertEqual(
            funcs_shared.param_binding_ctype(gen, 'digits', 'acc', 'MojoList *'),
            'MojoList *')


class ReconcileParamContainers(unittest.TestCase):
    """`module_gen._gmh_reconcile_param_container_kinds` -- step 4. Its
    first loop read `_inferred_param_types` with `.get(_rn)` + truthiness
    while the second loop already used membership."""

    def _owner(self, var_types, param_types, container_types):
        return _Tables(
            _inferred_var_types=_Table(var_types),
            _inferred_param_types=_Table(param_types),
            _param_box_names=_Table({}),
            _mixed_kind_params=_Table({}),
            _param_container_types=_Table(container_types))

    def test_existing_entry_is_reconciled_in_place(self):
        owner = self._owner({'digits': {'acc': 'MojoList *'}},
                            {'digits': {'acc': 'MojoList *'}},
                            {'digits': {'acc': 'MojoList *'}})
        module_gen._gmh_reconcile_param_container_kinds(owner)
        self.assertEqual(owner._inferred_param_types['digits']['acc'],
                         'MojoList *')

    def test_missing_entry_is_created_empty(self):
        owner = self._owner({'newfn': {'x': 'int64_t'}}, {}, {})
        module_gen._gmh_reconcile_param_container_kinds(owner)
        self.assertEqual(owner._inferred_param_types['newfn'], {})


class RefuseMixedContainerParams(unittest.TestCase):
    """`module_gen._gmh_refuse_mixed_container_params` -- the demotion
    that runs on the resolved contract before any signature is emitted.
    It read five tables with `.get(...) or set()/{}`, `_mc_inf.get(pk)`
    three times, and `_container_param_kinds.get(...)` + `is not None`:
    the same miss-has-no-spelling hazard as the steps it sits between."""

    def _owner(self, noncontainer=None, strob=None, numeric=None,
               inferred=None, kinds=None, ctypes=None):
        return _Tables(
            _param_container_obs={'first_negative': {'items': {'MojoList *'}}},
            _param_noncontainer_obs=_Table(noncontainer or {}),
            _param_str_obs=_Table(strob or {}),
            _param_numeric_obs=_Table(numeric or {}),
            _inferred_param_types=_Table(
                inferred if inferred is not None
                else {'first_negative': {'items': 'MojoList *'}}),
            _container_param_kinds=_Table(
                kinds if kinds is not None
                else {'first_negative': {'items': 'MojoList *'}}),
            _param_container_types=_Table(
                ctypes if ctypes is not None
                else {'first_negative': {'items': 'MojoList *'}}))

    def test_unmixed_parameter_is_left_alone(self):
        owner = self._owner()
        module_gen._gmh_refuse_mixed_container_params(owner)
        self.assertEqual(
            owner._inferred_param_types['first_negative']['items'],
            'MojoList *')
        self.assertEqual(
            owner._param_container_types['first_negative']['items'],
            'MojoList *')

    def test_str_beside_container_demotes_to_the_word(self):
        owner = self._owner(strob={'first_negative': {'items'}})
        module_gen._gmh_refuse_mixed_container_params(owner)
        self.assertEqual(
            owner._inferred_param_types['first_negative']['items'], 'int64_t')
        self.assertNotIn(
            'items', owner._container_param_kinds['first_negative'])
        self.assertEqual(
            owner._param_container_types['first_negative']['items'], '')

    def test_number_beside_container_is_refused(self):
        owner = self._owner(strob={'first_negative': {'items'}},
                            numeric={'first_negative': {'items'}})
        self.assertRaises(RuntimeError,
                          module_gen._gmh_refuse_mixed_container_params, owner)

    def test_noncontainer_beside_container_demotes_to_the_word(self):
        owner = self._owner(noncontainer={'first_negative': {'items'}})
        module_gen._gmh_refuse_mixed_container_params(owner)
        self.assertEqual(
            owner._inferred_param_types['first_negative']['items'], 'int64_t')

    def test_missing_inferred_entry_is_a_noop(self):
        owner = self._owner(strob={'first_negative': {'items'}},
                            inferred={}, kinds={}, ctypes={})
        module_gen._gmh_refuse_mixed_container_params(owner)
        self.assertEqual(owner._inferred_param_types, {})


class _ModGen:
    def __init__(self, g2m, compiled=()):
        self._global_to_module = g2m
        self._compiled_modules = compiled


class _BareGen:
    """An owner that carries neither table at all."""


class ModuleQualifiedCallee(unittest.TestCase):
    """`module_gen._gmi_module_qualified_callee` -- the module-qualified branch
    of the container-evidence collection loop in `gen_module_impl`, the loop
    that records `_param_container_obs` for every step of the chain above.

    It reads `_global_to_module` through a `getattr(...) or {}` local, whose
    value type the compiled compiler does not record, so a one-arg `.get()`
    plus `is not None` is the miss-spelling hazard this whole file pins: the
    rule must be membership-then-index. Every table here refuses `.get()`, so
    a reader that goes back fails on the reference path too.
    """

    def _call(self, base, member):
        return CallExpr(MemberExpr(IdentExpr(base), member), [])

    def test_module_base_and_closure_member_returns_the_member(self):
        owner = _ModGen(_Table({'list': 'list'}))
        self.assertEqual(
            module_gen._gmi_module_qualified_callee(
                owner, self._call('list', 'append'),
                _Table({'append': ['items']})),
            'append')

    def test_compiled_module_base_resolves_without_global_to_module(self):
        owner = _ModGen(_Table({}), compiled=('mylib',))
        self.assertEqual(
            module_gen._gmi_module_qualified_callee(
                owner, self._call('mylib', 'helper'),
                _Table({'helper': ['n']})),
            'helper')

    def test_unknown_base_is_not_treated_as_a_module(self):
        owner = _ModGen(_Table({}))
        self.assertIsNone(
            module_gen._gmi_module_qualified_callee(
                owner, self._call('notamodule', 'append'),
                _Table({'append': ['items']})))

    def test_member_outside_the_closure_is_skipped(self):
        owner = _ModGen(_Table({'list': 'list'}))
        self.assertIsNone(
            module_gen._gmi_module_qualified_callee(
                owner, self._call('list', 'method_not_free'),
                _Table({'append': ['items']})))

    def test_owner_without_the_tables_resolves_nothing(self):
        self.assertIsNone(
            module_gen._gmi_module_qualified_callee(
                _BareGen(), self._call('list', 'append'),
                _Table({'append': ['items']})))


if __name__ == '__main__':
    unittest.main()
