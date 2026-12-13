#!/usr/bin/env python3
"""Regression: one shared `is_none_literal_expr` predicate for the GIR backend.

Fixed in d6c9a9042 (GIR part4-part3-part1, which deleted its bug doc): the literal-`None` predicate
was defined separately in `mojo/backend_gimple/emit_exprs.py` (the NoneLiteral
arm OR the bare `None` name, which is what `_list_literal_slot_kind` keys its
'n' byte on) and in `mojo/middle/resolve_shared.py` (the bare-name arm only).
This test pins the consolidation: the predicate lives once, in
`mojo/middle/exprtypes.py`, every consumer delegates to it, and its truth
table is the union of the two original arms. The `_is_none_literal` names in
`emit_exprs.py` / `resolve_shared.py` are REAL defs returning
`is_none_literal_expr(e)`, not aliases: the self-hosted compiler does not
resolve a RENAMED import, so `from ... import is_none_literal_expr as
_is_none_literal` became a weak "unavailable in compiled mode" stub returning
0 (see `resolve_shared._is_none_literal`). Identity (`is`) is therefore the
wrong pin for those two names; agreement on every case is the contract.

It needs no self-host build and no SELFHOST_OUT; it only imports the modules
and calls the predicate on hand-built AST nodes.

Run: `python3 test_gir_selfhost_worklist_part4_part3_part1.py`   (exit 0 = pass)
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from fire_compiler import IdentExpr, NoneLiteral  # noqa: E402
from mojo.middle import exprtypes  # noqa: E402
from mojo.middle.resolve_shared import _is_none_literal as resolve_pred  # noqa: E402
from mojo.backend_gimple.emit_exprs import _is_none_literal as emit_pred  # noqa: E402
from mojo.backend_gimple.emit_infra import is_none_literal_node  # noqa: E402

FAILURES: list[str] = []


def check(label: str, got, want) -> None:
    if got != want:
        FAILURES.append(f"{label}: got {got!r}, want {want!r}")


def main() -> int:
    pred = exprtypes.is_none_literal_expr

    # One home: the predicate is defined once, and every consumer reaches it
    # (the two `_is_none_literal` wrappers delegate; see the docstring for why
    # they cannot be the same object in the compiled compiler).
    check("resolve_shared delegates to the shared predicate",
          all(resolve_pred(x) == pred(x) for x in _cases()), True)
    check("emit_exprs delegates to the shared predicate",
          all(emit_pred(x) == pred(x) for x in _cases()), True)
    check("emit_infra's node predicate agrees on every case",
          all(is_none_literal_node(x) == pred(x) for x in _cases()), True)

    # Truth table: the union of the two original arms.
    check("IdentExpr('None') is None-literal", pred(IdentExpr('None')), True)
    check("IdentExpr('x') is not None-literal", pred(IdentExpr('x')), False)
    check("NoneLiteral() is None-literal", pred(NoneLiteral()), True)
    check("Python None is not None-literal", pred(None), False)

    if FAILURES:
        for f in FAILURES:
            print("FAIL:", f)
        return 1
    print("PASS: is_none_literal_expr is one predicate, truth table holds")
    return 0


def _cases():
    return [IdentExpr('None'), IdentExpr('x'), NoneLiteral(), None]


if __name__ == "__main__":
    sys.exit(main())
