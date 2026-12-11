# GIR self-host worklist part4, part 1, part 1: route `emit_infra.py` and `emit_methods.py` `_RuntimeKinded` writers through `mark_runtime_kinded_container`

Split from `GIR_selfhost_worklist-part4-part1` (hard). That doc's Status left the open-coded
`_RuntimeKinded` pairs outside the list-literal lowerings as a "later consolidation". This part
owns the writers in `emit_infra.py` and `emit_methods.py`. Sibling parts: `-part1-part2`
(`emit_calls.py`) and `-part1-part3` (`emit_exprs.py` concat arms). The tuple-literal sites are
`GIR_selfhost_worklist-part4-part2`.

## Goal

Replace the three open-coded `gen._struct_slot_kinds[X] = _RuntimeKinded([...])` +
`gen._word_mark_runtime_kinded(X)` pairs in these two files with one call to
`mark_runtime_kinded_container(gen, X)` (defined in `mojo/backend_gimple/emit_infra.py`, beside
`_RuntimeKinded`, ~9172). The helper writes the same row and the same runtime-kinded mark, plus
`_word_mark_slot_kinds`, which the open-coded pairs also set at each of these sites (checked:
`emit_infra.py` 342 and 8581 and `emit_methods.py` 8643 each call `_word_mark_slot_kinds` on the
same name in the same block, before or after the row write). So the change is behaviour-identical
by construction; only the spelling moves.

## Sites (measured 2026-12-11, `grep -n "_RuntimeKinded(" mojo/backend_gimple/`)

- `mojo/backend_gimple/emit_infra.py:342` — `_vpb`, the `*`-prefixed param loop in `_reset_func`
  (`for _vp in (params or ())`). Pair: row at 342, `_word_mark_slot_kinds` 343, runtime mark 344.
- `mojo/backend_gimple/emit_infra.py:8581` — `res`, the tagged-word arm of `_generator_to_list`
  (`api.get('mixed_slots') ...`). Pair: row 8581, slot-kinds 8582, runtime mark 8583.
- `mojo/backend_gimple/emit_methods.py:8643` — `ov`, the `mojo_list_append_kinded` arm of
  `_lower_list_method`. Pair: slot-kinds 8642, row 8643, runtime mark 8644, then
  `ginf.note_field_slot_kinds(gen, ov)` (keep that call where it is).

Not in scope: `emit_infra.py:3178` (`gen._word_mark_runtime_kinded(dst)` with no row write; a
mark, not a writer) and the helper's own body at ~9184-9186.

## Acceptance

- `grep -n "_RuntimeKinded(" mojo/backend_gimple/emit_infra.py mojo/backend_gimple/emit_methods.py`
  shows only the helper's definition (`class _RuntimeKinded`) and the single constructor call inside
  `mark_runtime_kinded_container`.
- Each of the three sites calls `mark_runtime_kinded_container(gen, <name>)` in place of its pair.
  Sites inside `emit_methods.py` call it as `ginf.mark_runtime_kinded_container(...)`, the way
  `emit_resolve.py` and `emit_exprs.py` already do.
- Surrounding statements (the `mojo_list_append_word` / `mojo_list_append_kinded` emit, and
  `note_field_slot_kinds`) are unchanged and in the same order.

## Done when

`python3 test_gir_selfhost_worklist_part4_part4.py` passes. That file's audit (a) scans
`WHOLE_FILES = ('emit_calls.py', 'emit_infra.py', 'emit_methods.py')`, and currently passes with
those three files unpaired-free. After this part the scan finds no writers in `emit_infra.py` or
`emit_methods.py`, and the `assert seen >= 10` floor will fail, because the count drops by three.
The part must change that floor to count the helper calls in the same files (the audit must still
prove the scan is alive, not pass vacuously): assert `emit_infra.py` and `emit_methods.py` together
contain exactly three `mark_runtime_kinded_container` call sites, in addition to the existing
checks. Run the file; it must pass with the audit extended, not with the floor lowered without a
replacement.

## Notes

- Do not add a second repr dispatch path (the part-1 Acceptance rule still applies).
- The probe (`strings/17`) verification stays with the parent doc; it needs a built self-host dir,
  and this part does not claim it.
