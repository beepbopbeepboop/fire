# GIR self-host worklist part4-part3, part 1: one shared `_is_none_literal` predicate

Split from `GIR_selfhost_worklist-part4-part3` (hard), which is the planning doc for the
self-hosted list-literal kind bytes (`'n'` for `None`, `'b'` for bool).

## Goal

The `None`-literal predicate is defined twice, with different shapes:

- `mojo/backend_gimple/emit_exprs.py:11893` `_is_none_literal`: `NoneLiteral` arm, or an
  `IdentExpr` whose name is the `None` type (`TypeLattice.is_none_type`). This is the one
  `_list_literal_slot_kind` uses to decide `'n'`.
- `mojo/middle/resolve_shared.py:3497` `_is_none_literal`: the `IdentExpr` arm only, with a
  docstring saying `NoneLiteral` is never constructed.

CLAUDE.md says two definitions of one predicate are a duplicate to consolidate. Move the
predicate to one home in `mojo/middle/exprtypes.py` (next to `is_python_bool_expr`, which
the slot-kind code already reaches as `gimple_exprtypes`), named `is_none_literal_expr`,
and have both call sites use it. This part changes no behaviour: the union of the two arms
is the emit_exprs definition, and resolve_shared's own docstring says the `NoneLiteral` arm
never fires there.

Out of scope and left alone: `gimple_codegen.py:7078` `_is_none_literal` is a method on a
different class (the Python reference's own copy). Record it in this part's Status if it is
found to differ; do not change it here.

## Acceptance

- Exactly one definition of the predicate under `mojo/` (`grep -rn "def .*is_none_literal"
  mojo/` shows the new home and nothing else among the two named files).
- `emit_exprs._is_none_literal` and `resolve_shared._is_none_literal` are the same callable
  (both import it; neither re-defines it).
- The predicate's answers are unchanged: `IdentExpr('None')` true, `IdentExpr('x')` false,
  a `NoneLiteral` true, `None` (Python) false.
- No `NoneLiteral` or `IdentExpr` class is imported in a way that breaks the middle tier's
  re-export rule (`mojo/middle/types.py` `*` re-export; CLAUDE.md "AST Nodes").

## Done when

New test `test_gir_selfhost_worklist_part4_part3_part1.py` (added by this part). It imports
the predicate from both `mojo.backend_gimple.emit_exprs` and `mojo.middle.resolve_shared`,
asserts they are the same object, and asserts the truth table in Acceptance. Run:

    python3 test_gir_selfhost_worklist_part4_part3_part1.py

Exit 0 is the pass. It runs with no self-host build and no `SELFHOST_OUT`.

## Notes

- Ordering: this is the first of the three parts. Part 3 edits the consolidated predicate,
  so land this first.
- Do not register the new test in `tools/suite.py` unless a later step asks for it.
- The fix for the self-hosted `None` slot (whether `is_none_type(e.name)` survives boxing)
  is part 3, not this part. This part is a pure consolidation.
