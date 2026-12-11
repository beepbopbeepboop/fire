SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part1, FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2, FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3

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
- 2026-12-10, worker bug-formal-x86-endtoend-memory-ceiling-o-4: BLOCKED, nothing
  landed in code. Measured state:
  - `python3 test_formal_lean_proof_memory_ceiling.py` → 9 tests, 1 FAIL:
    `test_wide_expr_record_is_fresh`. `formal/proof_memory_peaks.json`'s
    `wide_expr` record (peak 7987 MB, ran_at 2026-12-10T11:57:13Z) has no
    `text_sha256`, so it predates the fingerprint and measures the pre-split
    text. Part 1 has not re-measured it.
  - The fit decision cannot be made from this record: `proof_ceiling_mb(7987)`
    is `None` (needs > 8192 MB), but that describes the old text, not the split
    text.
  - Blocker: the measurement is the part 1 heavy run (about 2 h, alone, under
    memslot, which a light worker must not start). Not started here.
  - Exact next step: (1) run part 1 alone (`python3 tools/measure_proof_peaks.py
    wide_expr` under `tools/memslot.py`), commit the record; (2) rerun
    `test_formal_lean_proof_memory_ceiling.py`. If the peak is <= 6554 MB, take
    the fit branch above (enter `wide_expr` at `proof_ceiling_mb(peak)`, add the
    `wide_expr`-in-table assertion, update the `formal-x86-endtoend` count if the
    corpus outcome changed). If it is above 6554 MB, take the gap branch: record
    `peak - 6554` and the % reduction in the parent doc's Status and file
    `…-part4-part1-part4.md`.
  - Part 2's hoist is not needed unless part 1 shows the peak above 6554 MB.
- 2026-12-11, worker bug-mid-formal-x86-endtoend-memory-ceili-3: BLOCKED, nothing
  landed in code. Re-checked on HEAD:
  - `python3 test_formal_lean_proof_memory_ceiling.py` → 11 tests, 2 FAIL:
    `test_wide_expr_record_is_fresh` (wide_expr record still has no
    `text_sha256`; ran_at 2026-12-10T11:57:13Z, peak 7987 MB, returncode 1,
    wall 5642 s, from commit 110db3d1a) and `test_bigbody_proof` (no record for
    `bigbody_proof` — the part 2-part2 measurement, not yet run).
  - The fit/gap decision still cannot be made: the existing record measured the
    pre-fingerprint text, so it does not say what the current emitter produces.
  - Blocker: the fresh measurement is a heavy Lean run (about 1.5-2.5 h, alone,
    under memslot). Light workers must not run it. No code change is made here
    because the fit branch needs the measured peak.
  - Exact next step, for the integrator / controller: (1)
    `python3 tools/memslot.py --gb 8 --minutes 150 --label wide_expr -- python3 tools/measure_proof_peaks.py wide_expr`
    (alone); the record must then carry `text_sha256`. (2) Rerun
    `python3 test_formal_lean_proof_memory_ceiling.py`. Fit (peak <= 6554 MB):
    enter `wide_expr` at `proof_ceiling_mb(peak)` in `PROOF_MEMORY_MB`, add the
    `wide_expr`-in-table assertion, update the `formal-x86-endtoend` count if the
    outcome changed. Gap: record `peak - 6554` and the % reduction in the parent
    doc, file `…-part4-part1-part4.md`.
  - Note: a stale record with returncode 1 cannot be used as a fit input even at
    7987 MB; the fingerprint test exists to stop exactly that.
