# GIR self-host worklist part 9 part 2: a fast reference-path oracle for the two untyped-list programs

Split from `GIR_selfhost_worklist-part9` (hard). The parent's Done-when test
(`test_gir_selfhost_worklist_part9.py`) needs a self-hosted binary built by
`tools/selfhost_probe.py build`, about 15 minutes and 10 GB. Nothing in the fast tier checks the
reference answer those two programs depend on, so a regression in the reference chain (parent
Status, steps 1-4) would go unseen until the integrator's heavy run. This part adds that cheap
oracle, so the parent's self-host work has a fast tier to lean on.

## Goal

A fast test that compiles the two corpus programs on the reference path and asserts the C type the
reference gives each untyped list parameter: `digits`'s `acc` is `MojoList *` in
`funcs/32_recursion_accumulator.py`, and `first_negative`'s `items` is list-typed in
`params/21_early_returns.py`.

## Acceptance

- The generated C for `funcs/32_recursion_accumulator.py` declares `digits` with an `acc`
  parameter of type `MojoList *`.
- The generated C for `params/21_early_returns.py` declares `first_negative`'s `items` parameter as a
  list pointer (`MojoList *`).
- Both are produced by the reference path (`gimple_codegen` `_run_pipeline`), not the self-hosted
  binary, so the test needs no build.

## Done when

Test: `test_gir_selfhost_worklist_part9_part2.py` (new, at the repo root, added by this part).
Command: `python3 test_gir_selfhost_worklist_part9_part2.py`

The test must run in the fast tier: the implementer measures its wall time and peak memory first
(wrap the measurement in `python3 tools/memslot.py --gb 8 --label part9-part2 -- <cmd>`). If the
reference compile of either program does not fit in 8 GB or runs longer than the fast tier allows,
this part is too big as written: split it per program and say so in the Status, rather than
raising the limit.

The test passes before and after this part (it pins existing behaviour), so it is coverage, not a
fix: it is the part's landing, and the parent's Done-when test stays the proof of the self-host fix.

## Notes

- The reference answer is measured in the parent doc's Status (`fire.py --dump-full` gives
  `MojoList * digits_2f7ad9 (int64_t n, MojoList * acc)`). Reuse that check, not a new compile
  path, so the pin and the measurement cannot drift apart.
- Do not add the two programs to `tools/suite.py`. This test is a plain `test_*.py` in the
  repo root; registration is a separate decision for the owner.
