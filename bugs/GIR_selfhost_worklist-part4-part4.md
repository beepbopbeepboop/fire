# GIR self-host worklist part 4, part 4: remaining `_RuntimeKinded` writers and readers must not depend on the subclass tag

Split from `GIR_selfhost_worklist-part4` (hard): the `_RuntimeKinded` list-subclass tag is
lost in the compiled path (it lowers to a sentinel 0), so any code that SETS the tag by
writing `_RuntimeKinded([...])` into `gen._struct_slot_kinds` without also setting the
surviving WordFacts flag, or READS it by `isinstance` alone, silently loses the
runtime-kinded fact in the self-hosted compiler. Parts 1–2 own the literal-lowering
writers; this part owns every OTHER writer and every reader, so the class cannot recur
on the next corpus shape.

## Goal

Audit-complete pairing of the surviving flag at all non-literal `_RuntimeKinded` writers,
and reader checks that consult the WordFacts flag wherever `isinstance(..., _RuntimeKinded)`
was the only test — following the one already-correct pattern at `emit_resolve.py`
~6422/~6434 (placeholder + `_word_mark_slot_kinds` + `_word_mark_runtime_kinded`).

## Measured (2026-12-10, census)

`grep _RuntimeKinded(` over `mojo/backend_gimple/`: ~22 writer sites; exactly 2 pair with
`_word_mark_runtime_kinded` (both in `emit_resolve.py`). In scope HERE (all others are
parts 1–2's literal lowerings in `emit_exprs.py`):

- Writers: `emit_calls.py` ~5681 (chain), ~5740, ~9130, ~16594, ~18500/~18504 (slice
  propagation in `_lower_slice`'s static-kinds helper — note it also `isinstance`-checks
  the SOURCE row at ~18490 before propagating); `emit_infra.py` ~342 (`*args` packing),
  ~8490 (tagged-word generator drain — the very site the comment at ~8948 cites for the
  classes/20 fix, yet it pairs only with `_word_mark_slot_kinds`); `emit_methods.py`
  ~8498 (kind-mixing `append`); `emit_exprs.py` concat arms ~8652 and ~9454.
- Readers that `isinstance`-check `_RuntimeKinded`: `emit_infra.py::fold_kinds_may_mix`
  (~7495, rescued today only because `_word_has_slot_kinds` is asked first),
  `emit_infra.py::_struct_slot_kind_bytes` (~9079, returns None for the tag — correct
  semantics, but verify the compiled sentinel-0 value takes the same path),
  `emit_calls.py` subscript static-kinds read (~17824), and `_list_repr_fn` itself
  (~8954, already flag-aware — the model reader).

## Acceptance

- Audit clean: every `_RuntimeKinded([...])` assignment outside the part 1–2 literal
  sites is paired, on the same value, with `gen._word_mark_runtime_kinded(...)` — or
  routed through the one helper part 1 introduces beside `_RuntimeKinded`'s definition
  (`emit_infra.py` ~9066) if that helper exists. A `grep` census in the commit message
  shows no unpaired writer remains in scope.
- Each in-scope reader answers the same for a compiled-erased tag (sentinel) carrying the
  WordFacts flag as it does for a live `_RuntimeKinded` row in the reference.
- No behaviour change on the reference path: `test_gimple_list_repr_precedence.py`,
  `test_mixed_kind_name_representation.py` and `test_rowless_list_repr.py` still pass.

## Done when

New test `test_gir_selfhost_worklist_part4_part4.py` (added by this part; needs NO
self-hosted binary — it simulates the compiled erasure the way
`test_gimple_list_repr_precedence.py` case (c) simulates a compiled `.get()` miss). It
asserts (a) the source audit: every `_RuntimeKinded(` assignment in `emit_calls.py`,
`emit_infra.py`, `emit_methods.py` and the `emit_exprs.py` concat arms sits within the
same small block as a `_word_mark_runtime_kinded` call on the same variable; and (b) the
reader contract: with a hand-built gen whose `_struct_slot_kinds` value is the compiled
sentinel and whose WordFacts runtime-kinded flag is set, `_list_repr_fn` answers
`mojo_repr_list_kinds`. Command: `python3 test_gir_selfhost_worklist_part4_part4.py`.

## Notes

- Do not widen into the literal-lowering sites (parts 1–2) or the `b`/`n` byte tables
  (part 3); if the audit finds a writer whose value NEVER reaches a repr/kinds reader,
  pairing it is still correct — the flag is one bit — but do not invent readers for it.
- `emit_resolve.py` ~6422/~6434 is the precedent to match, not a site to change.
- If a reader's `isinstance` is load-bearing in a way the flag cannot express (e.g.
  `_struct_slot_kind_bytes` distinguishing "no static table" from "uniform table"),
  keep the branch and make the sentinel take it explicitly; record the reasoning in the
  code comment at that reader.
