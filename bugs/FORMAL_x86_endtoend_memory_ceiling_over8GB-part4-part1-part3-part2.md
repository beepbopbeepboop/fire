# FORMAL x86 endtoend memory ceiling: record the wide_expr gap and file the next reduction if its fresh peak does not fit (gap branch)

Part 2 of `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`
(see its SPLIT line). This is the gap branch of that doc's decision.
Depends on `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1.md`
(the fresh, fingerprinted `wide_expr` measurement; an integrator run, already filed
in `bugs/` and NOT repeated here). Siblings already on disk and NOT repeated here:
`bugs/mid/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part2.md` (hoist the
shared simp set, the parent doc's Option A reduction) and part 1 / part 3 of this
SPLIT (the fit branch, and the `formal-x86-endtoend` `expect=` reconciliation,
which only a fit can trigger).

## Goal

If the fresh peak does not fit, leave `wide_expr` out of `PROOF_MEMORY_MB`,
record the exact remaining gap where the next worker will find it, pin the
absence with a policy test, and make sure the next cost reduction is filed
exactly once.

Does not fit iff `formal.lean.proof_ceiling_mb(peak_rss_mb)` is `None`
(`formal/lean.py:405`), i.e. peak > 6554 MB at `CEILING_MARGIN = 1.25` /
`CEILING_MAX_MB = 8192` (`formal/lean.py:395-396`). The peak must come from
the fresh record only: a record whose `text_sha256` does not match the current
emitter says nothing about the current text, however recent its `ran_at`.

## Acceptance

- Precondition, checked first: `test_wide_expr_record_is_fresh` passes on the
  committed `formal/proof_memory_peaks.json` record (via
  `TestMemoryCeilingTableMatchesRecord._check_record_fresh`). If it does not
  pass, stop: record nothing from the stale peak, do not hand-edit the JSON,
  and finish `CONTROL-STATUS: PARTIAL` naming the measurement in part 1-part1
  above under `NOT DONE` (a heavy integrator run, about 2 h alone under
  `tools/memslot.py --gb 8 --minutes 150`; a light worker must not start it).
- Gap branch (`proof_ceiling_mb(peak)` is `None`):
  - No entry is added to `PROOF_MEMORY_MB` (`formal/lean.py:386-389` stays as
    it is for `wide_expr`) and `CEILING_MAX_MB` is not raised.
  - `test_formal_lean_proof_memory_ceiling.py`: add
    `TestMemoryCeilingTableMatchesRecord.test_wide_expr_ceiling_matches_policy`,
    mirroring the existing `test_bigbody_ceiling_matches_policy` in the same
    class: the record is fresh (`_check_record_fresh`, no new copy of that
    logic); on the `None` ceiling it asserts `wide_expr` is absent from
    `PROOF_MEMORY_MB` and `proof_memory_mb("wide_expr.lean")` returns
    `LEAN_MEMORY_MB`. (Written branch-complete like the bigbody test, so if
    it is ever re-run after a later fit it asserts the table entry instead of
    passing vacuously; in this gap part only the absence half is exercised.)
  - Record the gap in a dated Status entry in BOTH this doc and the original
    hard doc `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`:
    the fresh `peak_rss_mb`, `peak - 6554` MB over the fit line, and the %
    reduction still needed (`(peak - 6554) / peak * 100`, one decimal). The
    stale 7987 MB figure (1433 MB / 17.9%) must not be recorded as the gap:
    it measured the pre-split text.
  - Ensure the next reduction is filed exactly once, by this decision tree:
    1. If the hoist in
       `bugs/mid/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part2.md`
       has not landed yet (check that doc's Status and the emitter), it is
       the next reduction: name it as the next step in both Status entries
       and file nothing new. Do not duplicate it under `bugs/`.
    2. If that hoist has landed and the fresh peak still does not fit, file
       a new easy doc in `bugs/` (never `bugs/mid/` or `bugs/hard/`) for the
       `CHAIN_BLOCK` tunable named in the parent doc's round 5, with the stem
       `FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part4`
       (part 4 of the split): in
       `formal/x86_64_endtoend_test.py:4078`, `CHAIN_BLOCK = {"wide_expr": 16}`,
       try a smaller block (8, then 4; one variable at a time), update
       `PINNED["wide_expr"]` in `test_formal_x86_endtoend_hval_cost_baseline.py`
       in the same commit, keep `all_goals sorry` counts unchanged, and give
       that doc the split-chain Lean check as its Done-when test with the
       <= 6554 MB peak re-measurement belonging to the integrator. Commit it.
- Fit branch (`proof_ceiling_mb(peak)` is not `None`): make no change and add
  no policy test. Close this part as inapplicable with a dated Status entry
  in this doc recording the fresh peak and derived ceiling and that part 1
  owns the fit branch. Do not delete the original hard doc or its SPLIT line
  in that commit.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py::TestMemoryCeilingTableMatchesRecord::test_wide_expr_ceiling_matches_policy`
(pure Python plus the emitter text regeneration the freshness helper already
does; no Lean run, seconds).
Command: `python3 -m unittest test_formal_lean_proof_memory_ceiling.TestMemoryCeilingTableMatchesRecord.test_wide_expr_ceiling_matches_policy`

Use this method-specific command, not the whole file: the whole file is also
red on the unrelated missing `bigbody_proof` record (2 of the 3 current
failures), which is another stem's measurement and must not mask this part.
This part is done only on the gap branch, with the new test green, the gap
recorded in both Status sections, and the next reduction filed or correctly
pointed to exactly once. On the fit branch it is closed inapplicable as above.

## Status

- Filed 2026-12-11 by the replan of
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`.
  Not started. Gated on the fresh measurement in
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1.md`.
- Current state verified 2026-12-11: `formal/proof_memory_peaks.json`'s
  `wide_expr` record has no `text_sha256` (peak 7987 MB, `ran_at`
  2026-12-10T11:57:13Z, wall 5641.98 s, returncode 1), so it measures the
  pre-split text and `proof_ceiling_mb(7987)` being `None` is not a fit/gap
  decision. The hoist doc above is filed in `bugs/mid/` and not started.
  `python3 test_formal_lean_proof_memory_ceiling.py` runs 13 tests with
  3 failures: `test_wide_expr_record_is_fresh` plus the two unrelated
  `bigbody_proof` tests.
- Exact next step: land the measurement part, rerun the precondition test
  above, compute `proof_ceiling_mb(peak)` from the fresh record, then take
  the gap or fit branch exactly as written here and in part 1.
