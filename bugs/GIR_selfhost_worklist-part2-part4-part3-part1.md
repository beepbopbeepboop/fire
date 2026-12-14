# GIR self-host worklist part 2 part 4 part 3 part 1: checked bound-vs-declined classification of the 28 `**`-spread shapes

Split from `GIR_selfhost_worklist-part2-part4-part3` (hard, replanned 2026-12-13). The
decline-path fix for `**dict` spreads has landed on the reference compiler
(`_decline_spread_dict_pair` in `mojo/backend_gimple/emit_calls.py`, wrapper in
`gimple_codegen.py`). What is still missing is the acceptance item that records,
per shape, whether the call was BOUND BY NAME (binder) or DECLINED (the
`_expand_sole_spread_into_fixed_slots` `_kwp` read). Today that classification
lives only in the scratch script `record_binary_shapes.py` at the repo root,
which reads a built binary's `--dump-full` and is not a test.

## Goal

Turn the classification into a checked test on the reference compiler. The
binder and the decline path emit different runtime markers in the `.ci`, and the
reference compiler runs the same `emit_calls.py` the self-hosted build runs, so
its `.ci` classifies the 28 shapes the same way the binary's does. Then delete the
scratch script.

Markers (from `record_binary_shapes.py`):
- BINDER: `mojo_dict_pop_` present, `mojo_args_extend_word` absent.
- DECLINE: `mojo_args_extend_word` and `mojo_dict_get_` present, `mojo_dict_pop_` absent.
- Any other result is AMBIG and fails the test.

## Acceptance

- `python3 test_gir_selfhost_worklist_part2_part4_part3_part1.py` classifies each
  of the 28 programs (`PROGRAMS` plus `DECLINE_PROGRAMS` in
  `test_gir_selfhost_worklist_part2_part4_part3.py`) by dumping the `.ci` with the
  reference compiler (`python3 fire.py --dump-full <file>`; confirm the flag form
  on the reference CLI first, since the scratch script used a binary) and asserts
  the classification against an expected table written into the test.
- The expected table is the one the test asserts. Shapes that the parent doc
  names as declining (`_decline_spread_dict_pair` cases: dict variable operand,
  several `**` spreads beside a non-literal `*`, `double` parameter, `**[1, 2]`)
  must read DECLINE; the binder-bound guards (`binder_bound_*`) and the six
  `funcs/28` shapes must read BINDER.
- `record_binary_shapes.py` is deleted in the same commit. Its hard-coded
  `/private/var/folders/...` temp path goes with it.
- Table recorded in the parent doc's Status (replacing the "not recorded" note),
  with the date.

## Done when

    python3 test_gir_selfhost_worklist_part2_part4_part3_part1.py

passes (exit 0, every one of the 28 shapes classified as expected, none AMBIG).
Run it under `python3 tools/memslot.py --gb 8 --label gir-part2-4-3-p1 -- python3 test_gir_selfhost_worklist_part2_part4_part3_part1.py`;
each program is a tiny single-file dump, so the wall time is seconds per shape.

## Notes

- This part does not claim the binary agrees. It fixes the reference-side
  classification; part2 measures the binary.
- If a reference `.ci` for a shape classifies differently from what the parent
  doc's Status says, do not force the table to match. Record the measured result
  and report the mismatch as a surprise in the commit message.
- Do not edit `emit_calls.py` in this part. It is a measurement and test part.
