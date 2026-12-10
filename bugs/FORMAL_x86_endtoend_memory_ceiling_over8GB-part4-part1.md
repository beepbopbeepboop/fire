# FORMAL x86 endtoend memory ceiling: re-measure wide_expr and enter it in PROOF_MEMORY_MB if it fits

Part 1 of bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4.md (see its SPLIT line).
Independent of part 2 (the other stem).

## Goal

Re-measure the real Lean peak of the `wide_expr` stem after the parent doc's
cost reductions (parts 1-3 of FORMAL_x86_endtoend_memory_ceiling_over8GB have
landed), and either enter it in the per-proof ceiling table or record the gap.

Last measured 2026-11-24: peak 7987 MB, returncode 1, wall 2231 s, recorded in
`formal/proof_memory_peaks.json`. That record predates the cost reductions, so
it is stale.

Fits iff `formal.lean.proof_ceiling_mb(peak)` is not `None`, i.e. peak <= 6554 MB.
At 7987 MB it does not fit today, so the cost reduction must bring the peak down
by at least 18% (7987 -> 6554) for the stem to enter the table.

## Acceptance

- `formal/proof_memory_peaks.json` has a fresh `wide_expr` record from this
  measurement: `peak_rss_mb`, `returncode`, `wall_s`, `ran_at` updated, produced by
  `python3 tools/measure_proof_peaks.py wide_expr` (the harness wraps `lean` in
  `tools/memslot.py --gb 8`).
- If `proof_ceiling_mb(peak)` is not `None`: `PROOF_MEMORY_MB["wide_expr"]` in
  `formal/lean.py` equals that ceiling, and if the corpus run now elaborates to
  `PROVED` (or `PROVED` with a counted hole), the `formal-x86-endtoend` `expect=`
  count in `tools/suite.py` is updated in the same commit.
- If the peak is above 6554 MB: `wide_expr` stays absent from `PROOF_MEMORY_MB`,
  and this doc's Status records the measured peak and the remaining gap
  (`peak - 6554` MB, and the % reduction still needed). Do NOT raise
  `CEILING_MAX_MB`.
- The measurement is a heavy step (about 37 minutes wall, 8 GB). It must run
  alone, under the memslot wrapper, not in a parallel batch with the other stem.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py` (pure Python, no Lean run).
Command: `python3 test_formal_lean_proof_memory_ceiling.py`

The existing `test_table_matches_the_measured_peaks` already passes on the stale
record, so it does not prove this part. Add one assertion to that file,
`test_wide_expr_record_is_fresh`: the JSON has a `wide_expr` record whose
`ran_at` is later than the commit that landed the parent doc's part 2/3 cost
reduction (find it with `git log --oneline -- formal/x86_64_endtoend_test.py`,
and use that commit's author date). The test then passes only after this
measurement is committed.

## Status

- Filed 2026-12-09 by the replan of FORMAL_x86_endtoend_memory_ceiling_over8GB-part4.
  Stale baseline: peak 7987 MB (2026-11-24), needs a >= 18% cut to fit.
