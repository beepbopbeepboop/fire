#!/usr/bin/env python3
"""Regression pin: list-literal slot kinds under the compiled-path model.

`_literal_slot_kinds` / `_list_literal_slot_kind` (mojo/backend_gimple/
emit_exprs.py) must answer `n` for a `None` slot and `b` for a bool slot --
literal or bool-valued name -- or the self-hosted compiler records `i` and
`repr([1, "two", None, True])` prints `0`/`1` where CPython prints
`None`/`True`. The reference path is pinned end to end by
`test_gir_selfhost_worklist_part4_part3_part2.py`; the `_bool_valued`
record/lookup round trip by `test_gir_selfhost_worklist_part4_part3_part3.py`.
Neither drives the slot-kind function itself with the erased name handles
the compiled backend hands back (two reads of one source name are different
int64 handles that only agree through the `_as_str` text view), which is the
compiled-only shape of the five one-line programs in the GIR self-host
worklist part4-part3-part3 measurement table:

    x = [None]                                  -> n
    x = [True]                                  -> b
    b = True; x = [b]                           -> b
    x = [1, "two", None, True]                  -> ipnb
    print({"outer": {"inner": [None]}})         -> inner row n

This test models that path the way the part3 pin does: it installs a
normalizing `_as_str` view in every module that touches the key
(emit_exprs, emit_stmts and exprtypes bind it separately) and runs the REAL
`_record_bool_valued` -> `_literal_slot_kinds` round trip on erased handles.
A change that drops the `_as_str` routing on either arm answers `i` here
while every reference-path test stays green. The reference-path controls at
the end run on the real identity views and pin that nothing changes there.

The `'o'` arm is driven the same way (`default = None; [default] -> o`):
the original version of this pin pre-seeded an empty `_none_bound_names`
cache, which bypassed `none_bound_locals`' walk of `_cur_func_body` and its
per-function cache entirely -- the two shapes (an `AssignStmt` binding and a
`VarDecl` binding, both on erased handles, cache absent then cached then
cleared as `_reset_func` clears it) are now modelled explicitly. Dropping
the `_as_str` routing in `none_bound_locals`' adds (or in the `'o'` arm's
membership read) answers `i` for `[default]` here while the n/b cases
stay green.

The pin also drives the gate that decides whether the kinds row is recorded
at all (`_literal_needs_kinds`): the five shapes must not only SPELL
`n`/`b`/`ipnb` but pass the gate, and a homogeneous unproven word (`[y]`, an
`int64_t` element no int-word mark proves) must not -- recording an `'i'` row
for it would describe a boxed node/string slot as an integer. The lowered
element/value type strings stay real strings here, as they are in the
compiled compiler (type spellings and temp names are generated `char *`s;
only AST name fields erase to handles), so the cases drive the real
`_provably_int_word` guard with `_Gen._word_is_int_word` answering False for
an unmarked name.

The built-binary verdict (`test_gir_selfhost_worklist_part4_part3.py` with
SELFHOST_OUT) remains the proof for the compiled compiler itself; this pin
covers the detection arms that verdict depends on, at gb8 cost.

Run:  python3 test_gir_slot_kind_compiled_model.py   (exit 0 = pass)
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from fire_compiler import (AssignStmt, BoolLiteral, IdentExpr, IntLiteral,  # noqa: E402
                           StringLiteral, VarDecl)
from mojo.backend_gimple import emit_exprs, emit_stmts  # noqa: E402
from mojo.middle import exprtypes  # noqa: E402

FAILURES: list = []


def check(label: str, got, want) -> None:
    if got != want:
        FAILURES.append(f"{label}: got {got!r}, want {want!r}")


class _Gen:
    """Minimal stand-in for GimpleGen: only the tables the slot-kind arms
    read on these shapes -- `_bool_valued` (record/lookup), the cached
    `_none_bound_names` (empty by default: nothing here is None-bound; the
    `'o'`-arm cases pass `None` and a body so the REAL `none_bound_locals`
    walk computes it), plus the `_quick_type` fallthrough and
    `_locally_binds_name` the bool predicate consults."""

    def __init__(self, none_bound_names=None, cur_func_body=()):
        self._bool_valued = set()
        # `None` here is the _reset_func-cleared cache state the walk
        # replaces; the default empty set is the already-cached state.
        self._none_bound_names = (
            set() if none_bound_names is None and not cur_func_body
            else none_bound_names)
        self._cur_func_body = list(cur_func_body)
        self.func_return_types = {}

    def _quick_type(self, node):
        return 'int64_t'

    def _locally_binds_name(self, name):
        return False

    def _word_is_int_word(self, name):
        # No int-word mark: an unproven `int64_t` word, the case
        # `_literal_needs_kinds`' homogeneous-'i' guard refuses a row for.
        return False


class _Erased:
    """A name the compiled backend erased to an int64 handle: two reads of
    the same source name hand back DIFFERENT instances that only compare
    equal through the backend's static str view."""

    __slots__ = ('text',)

    def __init__(self, text: str):
        self.text = text


def _compiled_str_view(v):
    if isinstance(v, _Erased):
        return v.text
    return v


def _slot_kinds(gen, lowered) -> str:
    return emit_exprs._literal_slot_kinds(gen, lowered)


def _needs_kinds(gen, lowered, elem) -> bool:
    return emit_exprs._literal_needs_kinds(
        gen, elem, _slot_kinds(gen, lowered), lowered)


def _modelled_cases() -> None:
    gen = _Gen()
    # `b = True` recorded through the erased handle the store read; the use
    # below reads a SECOND erased handle for the same name.
    emit_stmts._record_bool_valued(gen, _Erased('b'), BoolLiteral(True))

    check("compiled model: [None] -> n",
          _slot_kinds(gen, [(IdentExpr(_Erased('None')), 'int64_t', '')]), 'n')
    check("compiled model: [True] -> b",
          _slot_kinds(gen, [(BoolLiteral(True), 'int', '')]), 'b')
    check("compiled model: [b] (bool-valued name) -> b",
          _slot_kinds(gen, [(IdentExpr(_Erased('b')), 'int', '')]), 'b')
    check("compiled model: [1, \"two\", None, True] -> ipnb",
          _slot_kinds(gen, [(IntLiteral(1), 'int64_t', ''),
                            (StringLiteral('two'), 'char *', ''),
                            (IdentExpr(_Erased('None')), 'int64_t', ''),
                            (BoolLiteral(True), 'int', '')]), 'ipnb')
    # The dict-nested inner list lowers through the same call; its row is
    # the [None] arm above, recorded on the inner list.
    check("compiled model: inner [None] -> n",
          _slot_kinds(gen, [(IdentExpr(_Erased('None')), 'int64_t', '')]), 'n')
    check("compiled model: control [5] -> i",
          _slot_kinds(gen, [(IntLiteral(5), 'int64_t', '')]), 'i')
    check("compiled model: control [y] unrecorded name -> i",
          _slot_kinds(gen, [(IdentExpr(_Erased('y')), 'int64_t', '')]), 'i')

    # The recording gate over the same shapes: a row must be recorded for
    # every shape above. Element types are the spellings the lowering joins
    # for these literals (`int` for a bool slot, `int64_t` otherwise).
    check("compiled model gate: [None] records a row",
          _needs_kinds(gen, [(IdentExpr(_Erased('None')), 'int64_t', '_t1')],
                       'int64_t'), True)
    check("compiled model gate: [True] records a row",
          _needs_kinds(gen, [(BoolLiteral(True), 'int', '_t1')], 'int'), True)
    check("compiled model gate: [b] records a row",
          _needs_kinds(gen, [(IdentExpr(_Erased('b')), 'int', '_t1')], 'int'),
          True)
    check("compiled model gate: composite ipnb records a row",
          _needs_kinds(gen, [(IntLiteral(1), 'int64_t', '_t1'),
                             (StringLiteral('two'), 'char *', '_t2'),
                             (IdentExpr(_Erased('None')), 'int64_t', '_t3'),
                             (BoolLiteral(True), 'int', '_t4')], 'int64_t'),
          True)
    check("compiled model gate: control [5] records a row",
          _needs_kinds(gen, [(IntLiteral(5), 'int64_t', '_t1')], 'int64_t'),
          True)
    # No over-fire: a homogeneous 'i' row over an `int64_t` word element
    # nothing proves an integer (`[y]`) must NOT be recorded -- the row
    # would render a boxed slot as its address (the guard's own docstring).
    check("compiled model gate: [y] unproven word records no row",
          _needs_kinds(gen, [(IdentExpr(_Erased('y')), 'int64_t', 'yvar')],
                       'int64_t'), False)

    # A rebind to an int clears the mark on the same erased key.
    emit_stmts._record_bool_valued(gen, _Erased('b'), IntLiteral(5))
    check("compiled model: [b] after int rebind -> i",
          _slot_kinds(gen, [(IdentExpr(_Erased('b')), 'int', '')]), 'i')

    # The 'o' arm: a name SOME binding sets to None (`default = None`, then
    # maybe `default = parse()`), both spellings, on erased handles. The
    # cache starts in its _reset_func-cleared state (None), so this drives
    # the real `none_bound_locals` walk of `_cur_func_body`, not a
    # pre-seeded set.
    body = [AssignStmt(target=IdentExpr(_Erased('maybe')),
                       value=IdentExpr(_Erased('None'))),
            VarDecl(name=_Erased('default'), type_ann=None,
                    value=IdentExpr(_Erased('None')))]
    gen_o = _Gen(none_bound_names=None, cur_func_body=body)
    check("compiled model: [default] (VarDecl None-bound) -> o",
          _slot_kinds(gen_o, [(IdentExpr(_Erased('default')), 'int64_t', '')]), 'o')
    check("compiled model: [maybe] (AssignStmt None-bound) -> o",
          _slot_kinds(gen_o, [(IdentExpr(_Erased('maybe')), 'int64_t', '')]), 'o')
    check("compiled model: [y] with a None-bound body -> i (no over-fire)",
          _slot_kinds(gen_o, [(IdentExpr(_Erased('y')), 'int64_t', '')]), 'i')
    check("compiled model gate: [default] 'o' records a row",
          _needs_kinds(gen_o, [(IdentExpr(_Erased('default')), 'int64_t',
                                '_t1')], 'int64_t'), True)
    # The walk cached its answer on the gen (the second read above already
    # took the cached path); resetting the cache as _reset_func does
    # recomputes the same set from the same body.
    cached = gen_o._none_bound_names
    check("compiled model: none_bound_locals cached after first walk",
          emit_exprs.none_bound_locals(gen_o) is cached, True)
    gen_o._none_bound_names = None
    check("compiled model: none_bound_locals recomputes after reset",
          emit_exprs.none_bound_locals(gen_o), {'maybe', 'default'})


def _reference_controls() -> None:
    gen = _Gen()
    emit_stmts._record_bool_valued(gen, 'b', BoolLiteral(True))
    check("reference: [None] -> n",
          _slot_kinds(gen, [(IdentExpr('None'), 'int64_t', '')]), 'n')
    check("reference: [True] -> b",
          _slot_kinds(gen, [(BoolLiteral(True), 'int', '')]), 'b')
    check("reference: [b] (bool-valued name) -> b",
          _slot_kinds(gen, [(IdentExpr('b'), 'int', '')]), 'b')
    check("reference: [1, \"two\", None, True] -> ipnb",
          _slot_kinds(gen, [(IntLiteral(1), 'int64_t', ''),
                            (StringLiteral('two'), 'char *', ''),
                            (IdentExpr('None'), 'int64_t', ''),
                            (BoolLiteral(True), 'int', '')]), 'ipnb')
    gen_o = _Gen(none_bound_names=None, cur_func_body=[
        VarDecl(name='default', type_ann=None,
                value=IdentExpr('None'))])
    check("reference: [default] (VarDecl None-bound) -> o",
          _slot_kinds(gen_o, [(IdentExpr('default'), 'int64_t', '')]), 'o')
    check("reference gate: [None] records a row",
          _needs_kinds(gen, [(IdentExpr('None'), 'int64_t', '_t1')],
                       'int64_t'), True)
    check("reference gate: [y] unproven word records no row",
          _needs_kinds(gen, [(IdentExpr('y'), 'int64_t', 'yvar')], 'int64_t'),
          False)


def main() -> int:
    # The three modules bind `_as_str` separately; the compiled view must be
    # installed in all three or one arm reads the raw handle.
    saved = (emit_exprs._as_str, emit_stmts._as_str, exprtypes._as_str)
    emit_exprs._as_str = _compiled_str_view
    emit_stmts._as_str = _compiled_str_view
    exprtypes._as_str = _compiled_str_view
    try:
        _modelled_cases()
    finally:
        emit_exprs._as_str, emit_stmts._as_str, exprtypes._as_str = saved

    _reference_controls()

    if FAILURES:
        for f in FAILURES:
            print("FAIL:", f)
        return 1
    print("PASS: slot kinds n/b/b/ipnb/o and recording gate under the "
          "compiled-path model; reference controls unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())
