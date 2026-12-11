# FORMAL x86 endtoend memory ceiling: enter wide_expr in PROOF_MEMORY_MB if the current peak fits, else record the gap

Part 3 of `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.md`
(see its SPLIT line). Depends on part 1 (a fresh measured record). Depends on
part 2 only if part 2 landed.

## Goal

Make the fit decision on the measured record of the CURRENT text and act on it.
- If `formal.lean.proof_ceiling_mb(peak)` is not `None` (peak <= 6554 MB):
  enter `wide_expr` in `PROOF_MEMORY_MB` in `formal/lean.py` at that ceiling,
  and if the corpus run now elaborates to PROVED (or PROVED with a counted
  hole), update the `formal-x86-endtoend` `expect=` count in `tools/suite.py`
  in the same commit.
- If the peak is above 6554 MB: leave `wide_expr` out of `PROOF_MEMORY_MB`,
  record the measured peak and the remaining gap (`peak - 6554` MB, and the %
  reduction still needed) in the parent doc's Status, and file the next
  reduction as `…-part4-part1-part4.md` (smaller `CHAIN_BLOCK` in
  `formal/x86_64_endtoend_test.py`'s `CHAIN_BLOCK`, the tunable from round 5).
  Do NOT raise `CEILING_MAX_MB`.

## Acceptance

- Fit branch: `PROOF_MEMORY_MB["wide_expr"]` equals the ceiling from
  `proof_ceiling_mb(peak)`. The `formal-x86-endtoend` count in `tools/suite.py`
  matches the run's checked count if the corpus outcome changed.
- Gap branch: no `PROOF_MEMORY_MB` change; the parent doc's Status records the
  peak and the gap; the next part is filed and committed.
- Add a test assertion that `wide_expr` is in `PROOF_MEMORY_MB` in the fit
  branch. The existing `test_table_matches_the_measured_peaks` passes whether or
  not the stem is absent, so it does not prove this part by itself.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py` (pure Python, no Lean run).
Command: `python3 test_formal_lean_proof_memory_ceiling.py`

This part is done only on the FIT branch, with the new `wide_expr`-in-table
assertion passing. On the gap branch the part is not done; its output is the
recorded gap and the filed next part, and the controller keeps this doc open.

## Status

- Filed 2026-12-10 by the replan of
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.md`.
  Not started. Gated on part 1's measured record.
