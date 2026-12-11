# GIR self-host worklist part 9 part 3: `first_negative(items)` in params/21 keeps its untyped `items` as a list in the self-hosted binary

Split from `bugs/hard/GIR_selfhost_worklist-part9.md` (hard). The parent's acceptance names two corpus
programs. Part 2 covers `funcs/32_recursion_accumulator.py` (`digits`). This part covers
`params/21_early_returns.py` (`first_negative(items)`, an untyped list parameter), which the parent
measured only as "also a list" on the reference path. Its self-host chain was never read.

## Goal

Make `first_negative`'s untyped `items` parameter keep its list type under the self-hosted binary. Run
part 1's `chain` subcommand on it first, because the step that differs may be the same one part 2 finds
for `digits:acc` (then this part only needs its own test to pass once part 2 lands), or a different one.

## Acceptance

- `python3 tools/selfhost_probe.py chain <dir> first_negative:items --file
  tools/pydiff_corpus/params/21_early_returns.py` shows all four steps identical on both sides, after
  this part's change.
- Under the built self-hosted binary, `tools/selfhost_probe.py probe <dir>
  tools/pydiff_corpus/params/21_early_returns.py` reports `identical`.
- The reference output for params/21 is unchanged.

## Done when

New test `test_gir_selfhost_worklist_part9_first_negative.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/params/21_early_returns.py` and
asserts the verdict is `identical`. It fails when `SELFHOST_OUT` is unset and names the variable.
Run it with `SELFHOST_OUT=<dir> python3 -m unittest test_gir_selfhost_worklist_part9_first_negative`.

## Notes

- Ordering: start after part 2 is landed, or with part 2's `chain` reading in hand. If the reading is
  the same step as part 2's, do not fix it twice: part 2's commit should already make this program
  `identical`, and this part then lands only its test and deletes this doc.
- If it differs at a step part 2 did not touch, fix it at that step, in the same way part 2 is
  required to: one place, no second route to the container type.
- The parent's `test_gir_selfhost_worklist_part9.py` runs both programs and stays until this part and
  part 2 have both landed; then delete the parent doc in the same commit as the last of them.
