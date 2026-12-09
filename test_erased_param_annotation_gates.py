#!/usr/bin/env python3
"""Parameter-annotation gates must fire for an erased absent annotation.

The class `fire_compiler._ann_absent` exists for: on the self-hosted compiled
path an ABSENT parameter annotation (`params[i][1]`) reaches the reader as the
word 0, not Python's None ("None and 0 share bits", GIR stage 5c — see
`_ann_absent`'s docstring and `runtime/fire_runtime.c`'s note that the
`(name, annotation)` rows of a parameter list are 'p' slots whose unannotated
entry is NULL). So every `ptype is None` / `_ann is None` gate on an annotation
slot reads an unannotated parameter as ANNOTATED in the compiled compiler, and
the compiled engine silently answers the annotated-parameter question:

  * `_infer_param_types` skips usage inference for the parameter entirely;
  * `param_none_test_names` / `param_kind_test_names` never collect it, so the
    call site does not box the `None` / kind-test argument;
  * `param_boxed_names` runs the ANNOTATED conflict rule (annotation kind vs
    body bindings) instead of the annotation-less twin, and finds nothing to
    contradict;
  * `_returned_param_containers` / `_rebound_param_containers` collect no
    names, so the return/rebind container evidence never lands;
  * `_signature_ctypes` skips the method's QUALIFIED inferred-param lookup and
    falls to the bare-key default (int64_t) where the reference declares the
    resolved type;
  * `_selfhost_gen_self_param_ctype` early-returns for an extracted helper's
    unannotated `gen`/`self` param instead of typing it `GimpleGen *`.

Each function below is called twice: once with the reference spelling (`None`,
what CPython's parser stores) and once with the erased spelling (the word 0,
what the compiled compiler's tuple slot hands it). Every pair must agree, and
the reference answer must be the non-default one — a pair of empties would
prove nothing. Every erased case is RED on the unfixed tree (measured
2026-12-09: `{}` / `set()` / `int64_t` / `None` where the reference answers
`char *` / the name / `GimpleGen *`).

The same conversion landed at the default-literal evidence sites first (see
`test_default_literal_param_ctype_erased.py`); this file pins the remaining
PARAMETER-ANNOTATION gates of the same class. The sites inside the big
lowering passes (emit_loops' lambda params, emit_funcs' method-param seeds,
module_gen's Pass 3b/23e/method-seed loops, closures' inner-closure and
closure-scan loops, `_param_ctype`'s annotated/unannotated split) carry the
identical one-line conversion and are covered there by test_gimple.py's
reference-path suites plus the integrator's ab-native run.

Run:  python3 test_erased_param_annotation_gates.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fire_compiler import (
    AssignStmt, BinaryOp, CallExpr, ExprStmt, FunctionDef, IdentExpr,
    MemberExpr, NoneLiteral, ReturnStmt, StringLiteral, _ann_absent,
)
from mojo.middle import funcs_shared
from mojo.middle import infra_infer

# What an absent annotation is in the compiled compiler: the word 0.
ERASED_ABSENT = 0


class DummyGen:
    """The minimum gen the middle-tier param-type functions touch, in the
    shape `test_foreign_callable_table_step2_regression.py` already uses.
    `_resolve_type` answers the generic word for anything it cannot resolve,
    which is what the real one falls to for a non-annotation input."""

    def __init__(self):
        self.func_return_types = {}
        self._func_param_names = {}
        self._inferred_param_types = {}
        self._KNOWN_SIGS = {}
        self.struct_field_types = {}
        self._param_usage_scan_cache = {}

    def _resolve_type(self, t):
        return 'int64_t'


def _func(name, params, body, return_type=None):
    return FunctionDef(name=name, params=params, return_type=return_type,
                       body=body)


def test_ann_absent_contract():
    """The gate itself: None and the erased word 0 are both 'absent'; a real
    annotation (a non-empty string, both truthy) is not."""
    assert _ann_absent(None)
    assert _ann_absent(ERASED_ABSENT)
    assert not _ann_absent('char *')
    assert not _ann_absent(IdentExpr(name='Int'))


def test_infer_param_types_erased_annotation_infers_from_usage():
    """`def f(s): return s.upper()` — the string-method evidence must fire
    for an erased absent annotation exactly as it does for `None`."""
    def body():
        return [ReturnStmt(value=CallExpr(
            func=MemberExpr(obj=IdentExpr(name='s'), member='upper'),
            args=[]))]
    ref = infra_infer._infer_param_types(
        DummyGen(), _func('f', [('s', None)], body()))
    er = infra_infer._infer_param_types(
        DummyGen(), _func('f', [('s', ERASED_ABSENT)], body()))
    assert ref == {'s': 'char *'}, f"reference inference drifted: {ref!r}"
    assert er == ref, (
        f"erased absent annotation: _infer_param_types answered {er!r}, "
        f"the reference answers {ref!r}")


def test_param_none_test_names_erased_annotation_is_collected():
    """`def f(v): v is None` — an erased-annotation parameter must land in
    the None-test set (the call site boxes the None argument for it)."""
    def body():
        return [ExprStmt(value=BinaryOp(op='is',
                                        left=IdentExpr(name='v'),
                                        right=NoneLiteral()))]
    ref = infra_infer.param_none_test_names(
        DummyGen(), _func('f', [('v', None)], body()))
    er = infra_infer.param_none_test_names(
        DummyGen(), _func('f', [('v', ERASED_ABSENT)], body()))
    assert ref == {'v'}, f"reference spelling drifted: {ref!r}"
    assert er == ref, (
        f"erased absent annotation: param_none_test_names answered {er!r}, "
        f"the reference answers {ref!r}")


def test_param_kind_test_names_erased_annotation_is_collected():
    """`def f(x): isinstance(x, int)` — the kind-test set, same class."""
    def body():
        return [ReturnStmt(value=CallExpr(
            func=IdentExpr(name='isinstance'),
            args=[IdentExpr(name='x'), IdentExpr(name='int')]))]
    ref = infra_infer.param_kind_test_names(
        DummyGen(), _func('f', [('x', None)], body()))
    er = infra_infer.param_kind_test_names(
        DummyGen(), _func('f', [('x', ERASED_ABSENT)], body()))
    assert ref == {'x'}, f"reference spelling drifted: {ref!r}"
    assert er == ref, (
        f"erased absent annotation: param_kind_test_names answered {er!r}, "
        f"the reference answers {ref!r}")


def test_param_boxed_names_erased_annotation_takes_the_untyped_rule():
    """An unannotated parameter whose body reads it as two kinds must be
    boxed: the annotation-less twin (`untyped_param_mixed_kinds`) is the rule
    for it. With the erased word the pre-fix gate ran the ANNOTATED rule
    instead — annotation kind vs body bindings — and an absent annotation has
    no binding to contradict, so the name was dropped."""
    def body():
        return [
            ExprStmt(value=CallExpr(func=IdentExpr(name='isinstance'),
                                    args=[IdentExpr(name='selected'),
                                          IdentExpr(name='str')])),
            ExprStmt(value=CallExpr(func=IdentExpr(name='isinstance'),
                                    args=[IdentExpr(name='selected'),
                                          IdentExpr(name='list')])),
        ]
    ref = infra_infer.param_boxed_names(
        DummyGen(), _func('f', [('selected', None)], body()))
    er = infra_infer.param_boxed_names(
        DummyGen(), _func('f', [('selected', ERASED_ABSENT)], body()))
    assert ref == {'selected'}, f"reference spelling drifted: {ref!r}"
    assert er == ref, (
        f"erased absent annotation: param_boxed_names answered {er!r}, "
        f"the reference answers {ref!r}")


def test_returned_param_containers_erased_annotation_is_collected():
    """`def f(x) -> list: return x` — the returned-parameter container
    evidence keys on the UNANNOTATED parameter names."""
    def body():
        return [ReturnStmt(value=IdentExpr(name='x'))]
    ref = infra_infer._returned_param_containers(
        _func('f', [('x', None)], body(), return_type='list'))
    er = infra_infer._returned_param_containers(
        _func('f', [('x', ERASED_ABSENT)], body(), return_type='list'))
    assert ref == {'x': 'MojoList *'}, f"reference spelling drifted: {ref!r}"
    assert er == ref, (
        f"erased absent annotation: _returned_param_containers answered "
        f"{er!r}, the reference answers {ref!r}")


def test_rebound_param_containers_erased_annotation_is_collected():
    """`def walk(live): live = set(live); ...` — the rebinding evidence keys
    on the UNANNOTATED parameter names."""
    def body():
        return [AssignStmt(
            target=IdentExpr(name='live'),
            value=CallExpr(func=IdentExpr(name='set'),
                           args=[IdentExpr(name='live')]))]
    ref = infra_infer._rebound_param_containers(
        DummyGen(), _func('walk', [('live', None)], body()))
    er = infra_infer._rebound_param_containers(
        DummyGen(), _func('walk', [('live', ERASED_ABSENT)], body()))
    assert ref == {'live': 'MojoSet *'}, f"reference spelling drifted: {ref!r}"
    assert er == ref, (
        f"erased absent annotation: _rebound_param_containers answered "
        f"{er!r}, the reference answers {ref!r}")


def test_signature_ctypes_erased_annotation_takes_the_qualified_lookup():
    """A struct method's unannotated parameter resolves through the method's
    QUALIFIED `_inferred_param_types` entry (the bare-key `_param_ctype`
    cannot see it). The erased word must take the same branch `None` takes."""
    class SigGen(DummyGen):
        def _param_ctype(self, pn, pt, node):
            # The bare-key default the qualified table exists to bypass:
            # an unannotated param with no bare-key evidence stays int64_t.
            return 'int64_t'

    node = _func('m', [('x', None)], [])
    outs = {}
    for label, pt in (('ref', None), ('erased', ERASED_ABSENT)):
        gen = SigGen()
        gen._inferred_param_types = {'S_m': {'x': 'char *'}}
        outs[label] = funcs_shared._signature_ctypes(
            gen, [('x', pt)], node, self_struct='S')
    assert outs['ref'] == ['char *'], f"reference spelling drifted: {outs['ref']!r}"
    assert outs['erased'] == outs['ref'], (
        f"erased absent annotation: _signature_ctypes answered "
        f"{outs['erased']!r}, the reference answers {outs['ref']!r}")


def test_selfhost_gen_self_param_ctype_erased_annotation_is_typed():
    """An extracted helper's unannotated `gen` first param is typed
    `GimpleGen *` once the registry pre-pass has run. The erased word must
    pass the annotated-parameter guard, not fail it."""
    saved = funcs_shared._selfhost_extracted_fn_index
    funcs_shared._selfhost_extracted_fn_index = lambda: {'helper_fn'}
    try:
        outs = {}
        for label, pt in (('ref', None), ('erased', ERASED_ABSENT)):
            gen = DummyGen()
            gen._selfhost_gimplegen_registered = True
            node = _func('helper_fn', [('gen', pt)], [])
            outs[label] = funcs_shared._selfhost_gen_self_param_ctype(
                gen, 'gen', pt, node)
    finally:
        funcs_shared._selfhost_extracted_fn_index = saved
    assert outs['ref'] == 'GimpleGen *', (
        f"reference spelling drifted: {outs['ref']!r}")
    assert outs['erased'] == outs['ref'], (
        f"erased absent annotation: _selfhost_gen_self_param_ctype answered "
        f"{outs['erased']!r}, the reference answers {outs['ref']!r}")


def test_sgfs_param_ct_erased_annotation_takes_the_default_evidence():
    """The frozen-sig param type of an UNANNOTATED parameter whose only
    evidence is its default value (`sentinel=''` is `char *`). The erased word
    must fall through to the same evidence `None` falls through to, not be
    resolved as if it were a real annotation."""
    from mojo.backend_gimple.emit_funcs import _sgfs_param_ct
    outs = {}
    for label, pt in (('ref', None), ('erased', ERASED_ABSENT)):
        gen = DummyGen()
        fn = _func('m', [('x', None)], [])
        fn.param_defaults = {'x': StringLiteral(value='')}
        outs[label] = _sgfs_param_ct(gen, {}, pt, 'x', None, 'x', 0, fn)
    assert outs['ref'] == 'char *', f"reference spelling drifted: {outs['ref']!r}"
    assert outs['erased'] == outs['ref'], (
        f"erased absent annotation: _sgfs_param_ct answered "
        f"{outs['erased']!r}, the reference answers {outs['ref']!r}")


if __name__ == '__main__':
    test_ann_absent_contract()
    test_infer_param_types_erased_annotation_infers_from_usage()
    test_param_none_test_names_erased_annotation_is_collected()
    test_param_kind_test_names_erased_annotation_is_collected()
    test_param_boxed_names_erased_annotation_takes_the_untyped_rule()
    test_returned_param_containers_erased_annotation_is_collected()
    test_rebound_param_containers_erased_annotation_is_collected()
    test_signature_ctypes_erased_annotation_takes_the_qualified_lookup()
    test_selfhost_gen_self_param_ctype_erased_annotation_is_typed()
    test_sgfs_param_ct_erased_annotation_takes_the_default_evidence()
    print("PASS: parameter-annotation gates fire for an erased absent annotation")