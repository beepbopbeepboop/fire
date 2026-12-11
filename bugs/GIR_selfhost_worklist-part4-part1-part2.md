# GIR self-host worklist part4, part 1, part 2: route `emit_calls.py` `_RuntimeKinded` writers through `mark_runtime_kinded_container`

Split from `GIR_selfhost_worklist-part4-part1` (hard). This part owns the seven open-coded
`_RuntimeKinded` pairs in `mojo/backend_gimple/emit_calls.py`. Sibling parts:
`-part1-part1` (`emit_infra.py`, `emit_methods.py`) and `-part1-part3` (`emit_exprs.py` concat
arms). The tuple-literal sites are `GIR_selfhost_worklist-part4-part2`.

## Goal

Replace each `gen._struct_slot_kinds[X] = ginf._RuntimeKinded(['int', 'str'])` +
`gen._word_mark_runtime_kinded(X)` pair in `emit_calls.py` with one call to
`ginf.mark_runtime_kinded_container(gen, X)` (defined in `mojo/backend_gimple/emit_infra.py`,
~9172). The helper writes the same row and the same runtime-kinded mark, and also calls
`_word_mark_slot_kinds`. The open-coded pairs at these sites do not all call `_word_mark_slot_kinds`
today, so **each site must be checked before it is converted**: if the site lacks the slot-kinds
mark, the conversion adds a WordFacts flag that did not exist, which is a behaviour change, not a
spelling change. For such a site, either (a) confirm the new flag is correct for that value (the
helper's docstring says every runtime-kinded word carries both flags) and record that in this
part's Status, or (b) keep the site's open-coded form and say in the Status why the flag must stay
absent. Do not convert silently.

## Sites (measured 2026-12-11, `grep -n "_RuntimeKinded(" mojo/backend_gimple/emit_calls.py`)

- `emit_calls.py:5774` — `_ch`, row then `_word_mark_runtime_kinded` at 5776.
- `emit_calls.py:5833` — `_res`, row at 5833, mark at 5835.
- `emit_calls.py:9224` — `res`, row at 9224, mark at 9226.
- `emit_calls.py:17041` — `t`, row at 17041, mark at 17043.
- `emit_calls.py:19050` — `t`, row at 19050, mark at 19051.
- `emit_calls.py:19060` — `t`, row at 19060 (inside an inner block), mark at 19061.
- `emit_calls.py:19065` — `t`, row at 19065, mark at 19066.

Re-check the line numbers before editing: this file is large and other lanes may have moved it.

## Acceptance

- `grep -n "_RuntimeKinded(" mojo/backend_gimple/emit_calls.py` shows no constructor call outside
  `emit_infra.py`'s helper; every site is `ginf.mark_runtime_kinded_container(gen, <name>)`.
- Each site has the Status entry described in Goal (slot-kinds mark present, or the reason it was
  kept open-coded).
- The surrounding code (the emit calls and the control flow around each pair) is unchanged.

## Done when

`python3 test_gir_selfhost_worklist_part4_part4.py` passes, with its audit (a) extended so that
`emit_calls.py` has no unpaired writers AND exactly the number of helper call sites this part
converted (seven minus any kept open-coded, which must be named in the test). The existing
`assert seen >= 10` floor counts writers, which drops by the converted count; replace it with a
floor that counts the helper call sites across the three `WHOLE_FILES`, so the scan still proves
it is alive. Do not lower the floor without a replacement.

## Notes

- Do not add a second repr dispatch path.
- The probe (`strings/17`) verification stays with the parent doc; this part does not claim it.
