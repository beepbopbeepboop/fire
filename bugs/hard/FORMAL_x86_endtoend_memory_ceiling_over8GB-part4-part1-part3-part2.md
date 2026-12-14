SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2-part1, FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2-part2

# FORMAL x86 endtoend memory ceiling: record the wide_expr gap and file the next reduction if its fresh peak does not fit (gap branch)

Part 2 of `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`
(see its SPLIT line). This is the gap branch of that doc's decision.
Depends on `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1.md`
(the fresh, fingerprinted `wide_expr` measurement; an integrator run, already filed
in `bugs/` and NOT repeated here). Siblings already on disk and NOT repeated here:
the shared-simp hoist (the parent doc's Option A reduction; landed 2026-12-12 in
`formal/x86_64_endtoend_test.py` as `SIMP_HOIST` — one `have hsimp<p>` bundle per
path in `_emit_leaf_rw` — its doc deleted with the fix) and part 1 / part 3 of this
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
    1. If the shared-simp hoist (the parent bug's hoist part; landed
       2026-12-12, its doc deleted with the fix) has not landed yet (check
       the emitter for `SIMP_HOIST`), it is
       the next reduction: name it as the next step in both Status entries
       and file nothing new. Do not duplicate it under `bugs/`.
    2. If that hoist has landed and the fresh peak still does not fit, file
       a new easy doc in `bugs/` (never `bugs/mid/` or `bugs/hard/`) for the
       `CHAIN_BLOCK` tunable named in the parent doc's round 5, with the stem
       `FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part4`
       (part 4 of the split): in
       `formal/x86_64_endtoend_test.py:4151`, `CHAIN_BLOCK = {"wide_expr": 16}`,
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
- 2026-12-11, worker bug-formal-x86-endtoend-memory-ceiling-o-3. The
  precondition is checked first and is still NOT met, so this round is
  PARTIAL: no gap is recorded, no branch is taken, `formal/lean.py` and
  `formal/proof_memory_peaks.json` are untouched (no hand edit of the stale
  peak), and this doc stays open.
  - Precondition run:
    `python3 tools/memslot.py --gb 8 --label fresh-check -- python3 -m unittest
    test_formal_lean_proof_memory_ceiling.TestMemoryCeilingTableMatchesRecord.test_wide_expr_record_is_fresh`
    -> 1 test, FAIL, 0.0 GB peak, in 0.001 s. It fails inside
    `_check_record_fresh` at the missing `text_sha256`; the record is
    `{peak_rss_mb: 7987, ran_at: 2026-12-10T11:57:13+00:00, wall_s: 5641.98,
    returncode: 1}`, i.e. the pre-split text. `proof_ceiling_mb(7987)` is
    `None`, but per this doc that is not a fit/gap verdict on the current
    text.
  - The heavy run has not started anywhere: `ps -eo pid,etime,rss,command |
    grep -E "measure_proof_peaks|wide_expr"` printed nothing (no match) at the
    time of this round.
  - Landed as real partial progress (code, not just the doc):
    `TestMemoryCeilingTableMatchesRecord.test_wide_expr_ceiling_matches_policy`
    in `test_formal_lean_proof_memory_ceiling.py`, branch-complete exactly as
    this doc specifies. It calls `_check_record_fresh` (no copy of the logic),
    then asserts absence from `PROOF_MEMORY_MB` plus
    `proof_memory_mb("wide_expr.lean") == LEAN_MEMORY_MB` when the derived
    ceiling is `None`, and the table entry plus resolver agreement when it is
    not. It is RED today for exactly the same precondition reason as
    `test_wide_expr_record_is_fresh` (the same missing `text_sha256`), so it
    adds no new failure class, and it goes green in EITHER branch the moment
    the fresh record is committed: on a gap the current table is already
    correct, on a fit it agrees with the entry part 3-part1 adds.
  - Coverage of the touched area:
    `python3 test_formal_lean_proof_memory_ceiling.py` -> 18 tests, 5
    failures: this new test plus the four existing measurement reds
    (`test_wide_expr_record_is_fresh`,
    `test_list_literal_index_record_is_fresh`, `test_bigbody_record_is_fresh`,
    `test_bigbody_ceiling_matches_policy`); the file was 17 tests / 4 failures
    before this commit. The "13 tests, 3 failures" readings in the entries
    above no longer describe the file (the two reds they did not list are
    `test_list_literal_index_record_is_fresh` and
    `test_bigbody_ceiling_matches_policy`).
  - Next reduction (decision-tree step 1): the hoist in the shared-simp
    part of the parent bug (since landed 2026-12-12; doc deleted with the
    fix) had NOT landed as of this entry - its Status then still said
    "Not started", and
    `formal/x86_64_endtoend_test.py` still carries only
    `CHAIN_BLOCK = {"wide_expr": 16}` (554be63ef) with no hoisted shared-simp
    `have`. So the hoist is the next reduction if the fresh peak misses
    6554 MB; nothing new was filed and no `...-part4.md` doc was created.
  - Exact next step (integrator, alone on the box):
    `python3 tools/memslot.py --gb 8 --minutes 150 --label wide-expr-split --
    python3 tools/measure_proof_peaks.py wide_expr`, then commit the record
    and rerun the Done-when command. If that is red on freshness again, the
    record did not carry the fingerprint of the text it measured. Gap (peak >
    6554 MB): no further code - the new test is already green-checkable;
    record `peak_rss_mb`, `peak - 6554` MB and `(peak - 6554) / peak * 100`
    to one decimal here and in the hard doc, and name the hoist as the next
    reduction. Fit (peak <= 6554 MB): `...-part4-part1-part3-part1` owns the
    table entry and its strict test; close this part inapplicable.
- 2026-12-11, worker bug-mid-formal-x86-endtoend-memory-ceili-2. Precondition
  re-checked and still NOT met: `python3 tools/memslot.py --gb 8 --label
  fresh-check -- python3 -m unittest
  test_formal_lean_proof_memory_ceiling.TestMemoryCeilingTableMatchesRecord.test_wide_expr_record_is_fresh
  test_formal_lean_proof_memory_ceiling.TestMemoryCeilingTableMatchesRecord.test_wide_expr_ceiling_matches_policy`
  -> 2 tests, both FAIL on the missing `text_sha256` of the committed
  `wide_expr` record (peak 7987 MB, pre-split text). No branch is taken: no
  gap or fit verdict, no `formal/lean.py` or JSON change. The policy test
  itself is already on master from the previous round (test file line 337).
  The fresh measurement (`python3 tools/measure_proof_peaks.py wide_expr`,
  about 2 h under `--minutes 150`) is the heavy integrator run and is not a
  light-worker job. The exact next step is unchanged from the entry above.
- 2026-12-14 (branch `work/a20n308-formal-x86-endtoend-memory-cei`,
  base `66623db7a` = master at round start): PLANNING round, PARTIAL,
  blocked on the integrator measurement. No Lean peak run was started
  here, no record was hand-written, and no change was made to
  `formal/lean.py` (`PROOF_MEMORY_MB`/`CEILING_MAX_MB`), to
  `formal/proof_memory_peaks.json`, to the emitter, or to any suite
  registration or memclass. This entry reconciles this doc (whose
  last entry predates the landed prerequisites) with the current
  tree; it takes neither the gap nor the fit branch, because the
  precondition below is still red. Superseded in this doc: the
  filed `--minutes 150` outer-wrap wording and the filed
  fit test phrased as `proof_ceiling_mb(peak)` alone.
- Ancestor check vs master (`git merge-base --is-ancestor <h>
  master`, HEAD = master `66623db7a` at check time): LANDED --
  prerequisite (a) `entry_ceiling_mb` (`b6c731d79`/`c0420eb41`),
  prerequisite (b) corpus per-stem ceiling
  (`0caa3bc10`/`4d524a8d6`), the shared-simp hoist
  (`e9c9f0b47`/`0106cfa79`; `SIMP_HOIST = frozenset({"wide_expr"})`
  in `formal/x86_64_endtoend_test.py`), the Decision B split
  (`253aeeff2`, `554be63ef`), the text fingerprint and freshness
  check (`b3b57e5f4`, `925df4669`), the bare-harness launch
  contract (`ed11d93bb`), and `fe31d846e` (dead `_step_simp`
  removal). No locus file (`formal/proof_memory_peaks.json`,
  `formal/lean.py`, `formal/x86_64_endtoend_test.py`,
  `tools/measure_proof_peaks.py`, the ceiling/cost/corpus test
  files) differs between `6de773074` and master.
- Reconciliation for this doc's branches, read through (a):
  the landed policy test decides by `entry_ceiling_mb(rec)`,
  not by `proof_ceiling_mb(peak)` alone. FIT = returncode 0 and
  ceiling not `None` (peak <= 6554 MB); GAP = returncode 0,
  ceiling `None`, peak > 6554 MB; REFUSED = returncode != 0 at
  any peak, which backs no entry whatever its peak. The
  branch-complete policy test named in Done-when is already
  landed (2026-12-11 round above) and needs no code here.
  Decision tree step 1 is closed: the hoist has landed, so the
  next reduction on a GAP is step 2 -- but NOT by filing the
  filed `...-part4-part1-part4` doc: this doc's SPLIT part 2
  (`bugs/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2-part2.md`,
  already on disk) already owns the `CHAIN_BLOCK` 16 -> 8
  reduction, and SPLIT part 1 owns the verdict/gap record.
  File nothing new; exactly-once is already satisfied there.
- Precondition re-run 2026-12-14, each under
  `tools/memslot.py --gb 8`: the targeted Done-when pair
  (`test_wide_expr_record_is_fresh`,
  `test_wide_expr_ceiling_matches_policy`) -> 2 tests, both FAIL
  at the missing `text_sha256`, in 0.001 s. Whole file
  `test_formal_lean_proof_memory_ceiling.py`: 26 ran, 7 FAIL
  lines -- the two `wide_expr` tests, `test_wide_recv_record_is_fresh`,
  `test_bigbody_record_is_fresh`,
  `test_list_literal_index_record_is_fresh`, and both stems of
  `test_over8gb_root_both_stems_elaborate_and_fit` -- the
  identical set to the measurement doc's 2026-12-14 census; the
  sibling-stem failures are not this part's locus. The committed
  `wide_expr` record is identified only (peak 7987 MB,
  returncode 1, wall 5641.98 s, `ran_at`
  2026-12-10T11:57:13+00:00, no `text_sha256`/`error`): no
  fit/gap verdict may be quoted from it. Current text probe
  through the harness's own `_generate`, unchanged: 408831
  chars, sha256
  `7e9f240c3f40cf0e94ef249fd6fc07bc65f6ec45d974ad20e48baebe17627241`,
  62 `have hblk`, 1736 `all_goals sorry`.
  `entry_ceiling_mb` on the stale record is `None`;
  `PROOF_MEMORY_MB` is `wide_recv`/`bigbody_proof` at 8192 with
  `wide_expr` absent, and `proof_memory_mb("wide_expr.lean")`
  is `LEAN_MEMORY_MB` (6144) -- correct table state, but on a
  stale refused record it is not a GAP verdict.
- Other named pins 2026-12-14, each under `--gb 8`: cost pins
  `test_formal_x86_endtoend_hval_cost_baseline.py` 2/2 OK;
  corpus pins `test_formal_x86_64_endtoend_memory_ceiling.py`
  13/13 OK; harness pins `test_measure_proof_peaks.py` 28/28 OK.
  Targeted suite memclass checks in `test_suite.py` (measured-peak
  coverage both directions, last-run peak log, over-provisioning,
  `--apply-peaks` trusts only PASSED >= 2 s runs, debt-line
  reasons, reservation/admission): 52 pass, 0 fail.
  `python3 tools/suite.py --list` exits 0 and still shows
  `formal-x86-endtoend` at 6.10 GB measured -> `module`
  (24 GB, 3.9x), 0 over-provisioned: no re-class was made (no
  MEASURED peak from a PASSED >= 2 s run was taken here, and a
  per-proof peak never backs a memclass). At every memslot
  status check this round the box was not alone (90.0 GB of the
  96.0 GB budget reserved, 6.0 GB free), and a `ps` walk showed
  no `measure_proof_peaks`/`wide_expr` run in flight, so the
  alone measurement was not started here. Ratchet before this
  entry: `python3 tools/dangling_doc_refs.py --ratchet` exits 0
  (540 `bugs/`-prefixed citations across 131 files, 90 bare
  across 46 files, all at or below baseline).
- Integrator steps, in order (supersedes the filed step):
  1. Freeze the emitter; regenerate the `wide_expr` text and
     confirm its sha256 still equals the probe above. If it
     differs, stop: a record for other text is stale on arrival.
  2. Run ALONE, harness-direct (bare invocation books its own
     8 GB reservation, inner cap 149 minutes around
     `lean -M 8192`, 9000 s wall budget):
     `python3 tools/measure_proof_peaks.py wide_expr`.
     No outer `--minutes 150` wrap; if fleet accounting requires
     a wrap, use >= 160 minutes, never 150 or the default.
  3. The harness writes the record itself (schema-validated);
     never hand-write one. Note peak, `peak - 6554` MB,
     returncode/`error`, wall, `ran_at`, `text_sha256`.
  4. Rerun the Done-when pair under `--gb 8`, then take exactly
     one row via `entry_ceiling_mb(rec)`: FIT -> the fit part
     owns the `PROOF_MEMORY_MB` entry (no `CEILING_MAX_MB`
     raise) and this part closes inapplicable here and in the
     original hard doc; GAP -> no table change, record peak,
     `peak - 6554` MB and the one-decimal % still needed (the
     one-command arithmetic in SPLIT part 1) in BOTH this doc
     and `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`,
     naming SPLIT part 2's `CHAIN_BLOCK` reduction as next and
     filing nothing new; REFUSED -> no entry whatever the peak,
     record returncode/`error`/peak, and the measurement
     remains the next step.
  5. Verify under `--gb 8` that the two `wide_expr` tests turn
     green in either branch and the cost pins stay 2/2 (sibling
     freshness failures may remain; do not claim the file green).
     Delete this doc only in the commit that completes its
     branch above, then rerun the dangling-doc-refs ratchet to
     zero new citations.
- NOT DONE: the fresh `wide_expr` measurement (step 2,
  integrator alone); the FIT/GAP/REFUSED classification and
  any table entry (step 4); the gap recording in both docs if
  GAP. No gate/bootstrap/native/full-check run was made.
- CONTROL-STATUS: PARTIAL
