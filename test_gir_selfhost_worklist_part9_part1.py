#!/usr/bin/env python3
"""GIR self-host worklist part 9 part 1: `funcs_shared._param_ctype` consults the
unanimous call-site container evidence itself, at the point it picks the default.

An unannotated parameter with no usage-inferred type used to fall straight to
`gen._resolve_type(None)` (`int64_t`), and only the later reconcile pass
(`param_binding_ctype`) applied `gen._param_container_types`. The signature
resolver now answers the same question directly, through one helper that both
call sites share.

Needs no self-hosted binary and no build: a stand-in `gen` carries only the
attributes `_param_ctype` reads, and the node is a `FunctionDef`-shaped object.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from mojo.middle import funcs_shared  # noqa: E402


class _Gen:
    """The attributes `_param_ctype` and `param_binding_ctype` read."""

    def __init__(self, inferred=None, containers=None, resolved='int64_t'):
        self._inferred_param_types = inferred if inferred is not None else {}
        self._param_container_types = containers if containers is not None else {}
        self._inferred_var_types = {}
        self._resolved = resolved

    def _resolve_type(self, ptype):
        return self._resolved


class _Node:
    """A `gimple_ctypes.FunctionDef`-shaped node: `name`, `param_defaults`, `body`."""

    def __init__(self, name, body=None):
        self.name = name
        self.param_defaults = {}
        self.body = body if body is not None else []


class ParamCtypeCallSiteContainer(unittest.TestCase):
    def test_unannotated_param_takes_unanimous_container_evidence(self):
        gen = _Gen(containers={'digits': {'acc': 'MojoList *'}})
        ct = funcs_shared._param_ctype(gen, 'acc', None, _Node('digits'))
        self.assertEqual(ct, 'MojoList *')

    def test_dict_and_set_evidence_are_applied_the_same_way(self):
        gen = _Gen(containers={'f': {'d': 'MojoDict *', 's': 'MojoSet *'}})
        self.assertEqual(funcs_shared._param_ctype(gen, 'd', None, _Node('f')), 'MojoDict *')
        self.assertEqual(funcs_shared._param_ctype(gen, 's', None, _Node('f')), 'MojoSet *')

    def test_scalar_or_conflicting_evidence_keeps_the_default(self):
        # '' is the contract's answer for disagreeing call sites; a scalar is not a
        # container kind. Neither may change the default.
        gen = _Gen(containers={'digits': {'acc': '', 'n': 'int64_t'}})
        self.assertEqual(funcs_shared._param_ctype(gen, 'acc', None, _Node('digits')), 'int64_t')
        self.assertEqual(funcs_shared._param_ctype(gen, 'n', None, _Node('digits')), 'int64_t')

    def test_absent_evidence_keeps_the_default(self):
        gen = _Gen()
        self.assertEqual(funcs_shared._param_ctype(gen, 'acc', None, _Node('digits')), 'int64_t')

    def test_usage_inferred_type_wins_over_container_evidence(self):
        gen = _Gen(inferred={'digits': {'acc': 'char *'}},
                   containers={'digits': {'acc': 'MojoList *'}})
        self.assertEqual(funcs_shared._param_ctype(gen, 'acc', None, _Node('digits')), 'char *')

    def test_annotated_param_ignores_container_evidence(self):
        gen = _Gen(containers={'digits': {'acc': 'MojoList *'}})
        ct = funcs_shared._param_ctype(gen, 'acc', 'Int', _Node('digits'))
        self.assertNotEqual(ct, 'MojoList *')

    def test_param_binding_ctype_uses_the_same_evidence(self):
        # The reconcile pass reads the same helper: a default-typed slot with
        # unanimous container evidence comes back as that container kind.
        gen = _Gen(containers={'digits': {'acc': 'MojoList *'}})
        self.assertEqual(
            funcs_shared.param_binding_ctype(gen, 'digits', 'acc', 'int64_t'),
            'MojoList *')
        self.assertEqual(
            funcs_shared.param_binding_ctype(gen, 'digits', 'n', 'int64_t'),
            'int64_t')


if __name__ == '__main__':
    unittest.main()
