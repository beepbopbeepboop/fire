SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part1-part1

# FORMAL x86 endtoend memory ceiling: enter wide_expr in PROOF_MEMORY_MB if its fresh peak fits (fit branch)

Part 1 of `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`
(see its SPLIT line). This is the fit branch of that doc's decision.
Depends on `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1.md`
(the fresh, fingerprinted `wide_expr` measurement; an integrator run, already filed
in `bugs/` and NOT repeated here). Siblings already on disk and NOT repeated here:
the shared-simp hoist (the gap-branch reduction from the parent doc; landed
2026-12-12 as `SIMP_HOIST` in `formal/x86_64_endtoend_test.py`, its doc
deleted with the fix) and part 2 / part 3 of
this SPLIT (the gap branch, and the `formal-x86-endtoend` `expect=` reconciliation).

## Goal

If the fresh record fits, enter `wide_expr` in `PROOF_MEMORY_MB` at exactly the
ceiling the policy derives from that record, and pin the entry with a strict
test that cannot pass while the stem is absent.

Fits iff `formal.lean.proof_ceiling_mb(peak_rss_mb)` is not `None`
(`formal/lean.py:405`), i.e. peak <= 6554 MB at `CEILING_MARGIN = 1.25` /
`CEILING_MAX_MB = 8192` (`formal/lean.py:395-396`). The peak must come from the
fresh record only: a record whose `text_sha256` does not match the current
emitter says nothing about the current text, however recent its `ran_at`.

## Acceptance

- Precondition, checked first: `test_wide_expr_record_is_fresh` passes on the
  committed `formal/proof_memory_peaks.json` record (it compares the record's
  `text_sha256` against the text the current emitter produces, via
  `TestMemoryCeilingTableMatchesRecord._check_record_fresh`). If it does not
  pass, stop: do not edit `formal/lean.py`, do not hand-edit the JSON record,
  and finish `CONTROL-STATUS: PARTIAL` naming the measurement in part 1-part1
  above under `NOT DONE` (it is a heavy integrator run, about 2 h alone under
  `tools/memslot.py --gb 8 --minutes 150`; a light worker must not start it).
- Fit branch (`proof_ceiling_mb(peak)` is not `None`):
  - `formal/lean.py`: `PROOF_MEMORY_MB["wide_expr"]` equals
    `proof_ceiling_mb(peak)` from the fresh record (the table is at
    `formal/lean.py:386-389`). Update the comment above it (`formal/lean.py:381-385`,
    which today says only `wide_recv` fits) so it no longer claims `wide_expr`
    exceeds the ceiling. `CEILING_MAX_MB` is not raised.
  - `test_formal_lean_proof_memory_ceiling.py`: add
    `TestMemoryCeilingTableMatchesRecord.test_wide_expr_is_in_proof_memory_table`
    asserting all of: the record is fresh (`_check_record_fresh`), the derived
    ceiling is not `None`, `PROOF_MEMORY_MB.get("wide_expr")` equals that
    ceiling, and `formal.lean.proof_memory_mb("wide_expr.lean")` agrees. The
    existing `test_table_matches_the_measured_peaks` does NOT prove this part:
    it passes in the gap branch too (absence is then correct), so it cannot
    distinguish "entered at the right ceiling" from "never entered".
  - Do not touch `tools/suite.py` in this part. The `formal-x86-endtoend`
    `expect=` count is part 3 of this SPLIT, because it can only change once
    an integrator corpus run shows whether the `wide_expr` outcome changed.
- Gap branch (`proof_ceiling_mb(peak)` is `None`): make no `formal/lean.py`
  change and add no in-table test. Close this part as inapplicable with a
  dated Status entry in this doc recording the fresh peak, the gap
  (`peak - 6554` MB and the % still needed) and that part 2 owns the gap
  branch. Do not delete the original hard doc or its SPLIT line in that commit.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py::TestMemoryCeilingTableMatchesRecord::test_wide_expr_is_in_proof_memory_table`
(pure Python plus the emitter text regeneration the freshness helper already
does; no Lean run, seconds).
Command: `python3 -m unittest test_formal_lean_proof_memory_ceiling.TestMemoryCeilingTableMatchesRecord.test_wide_expr_is_in_proof_memory_table`

Use this method-specific command, not the whole file: the whole file is also
red on the unrelated missing `bigbody_proof` record (2 of the 3 current
failures), which is another stem's measurement and must not mask this part.
This part is done only on the fit branch with the new test green. On the gap
branch it is closed inapplicable as above; that is not "done".

## Status

- Filed 2026-12-11 by the replan of
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`.
  Not started. Gated on the fresh measurement in
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1.md`.
- Current state verified 2026-12-11: `formal/proof_memory_peaks.json`'s
  `wide_expr` record has no `text_sha256` (peak 7987 MB, `ran_at`
  2026-12-10T11:57:13Z, wall 5641.98 s, returncode 1), so it measures the
  pre-split text and `proof_ceiling_mb(7987)` being `None` is not a fit/gap
  decision. `PROOF_MEMORY_MB` today holds only `wide_recv` (8192) and
  `list_literal_index` (6656); `wide_expr` is absent.
  `python3 test_formal_lean_proof_memory_ceiling.py` runs 13 tests with
  3 failures: `test_wide_expr_record_is_fresh` plus the two unrelated
  `bigbody_proof` tests.
- Exact next step: land the measurement part, rerun the precondition test
  above, compute `proof_ceiling_mb(peak)` from the fresh record, then take
  the fit or gap branch exactly as written here and in part 2.
