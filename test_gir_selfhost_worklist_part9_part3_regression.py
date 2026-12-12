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


if __name__ == '__main__':
    unittest.main()
