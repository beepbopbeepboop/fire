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
- 2026-12-13, branch `work/a20n228-formal-x86-endtoend-memory-cei`
  (base `b87e0ed60`, equal to master at round start): REAL PARTIAL,
  `CONTROL-STATUS: PARTIAL`. Prerequisite (b) landed here, adapted to the
  current tree (not cherry-picked); prerequisite (a) was already landed by
  a20n226 (`b6c731d79`, landed `c0420eb41`). The fit/gap decision itself has
  NOT been taken: the fresh measurement is still owed and is an integrator
  run alone, not started here. No `PROOF_MEMORY_MB` value, `CEILING_MAX_MB`,
  `formal/proof_memory_peaks.json` record, emitter text, or `tools/suite.py`
  registration/marker was changed; no memclass was re-classed, no record was
  hand-written, and no Lean peak or corpus run was started.
- Ancestor check against this base (prior rounds' pins): LANDED -- the
  Decision B split, the harness text fingerprint and freshness check, the
  shared-simp hoist, the bigbody record and entry (`PROOF_MEMORY_MB` is
  `wide_recv` and `bigbody_proof`, both 8192), a20n225's planning round for
  part3-part3 (`46afc719a`, in `61864d0e5`), and a20n226's prerequisite (a)
  (`b6c731d79`/`c0420eb41`: `entry_ceiling_mb` is the one record->entry
  reading). NOT ancestors, not relied on as landed: `cd50c5232` (a prior
  round of prerequisite (b), corpus consults the table; adapted below against
  a tree that has since gained the bigbody entry and `entry_ceiling_mb`),
  `f0a8dc7be` (superseded by (a)), `fa1ffbddd`, and `6cb88fc19` (an attempted
  peak run that recorded nothing).
- Ownership of (b), stated once: the a20n226 round recorded (b) as the
  part3-part3 sibling's locus and did not duplicate it in part 1. It lands
  HERE as this parent doc's next landable step (step 1 of the integrator
  sequences in part 1 and in part3-part3), because without it a fit entry
  decided by this doc would be dead: the corpus would still run the case at
  `-M 6144`. Part3-part3 remains the owner of the `formal-x86-endtoend`
  `expect=` reconciliation only; it must not re-land (b).
- Precondition re-measured 2026-12-13 before any edit, under
  `tools/memslot.py --gb 8`: `test_wide_expr_record_is_fresh` and
  `test_wide_expr_ceiling_matches_policy` FAIL, both exactly at the missing
  `text_sha256`; `test_table_matches_the_measured_peaks` and
  `test_resolver_reads_the_table` pass (12 ran incl. the corpus-memory file,
  2 failures). The committed record is still the stale one (peak 7987 MB,
  returncode 1, wall 5641.98 s, `ran_at` 2026-12-10T11:57:13Z, no
  `text_sha256`), so no FIT/GAP/REFUSED verdict on the current text exists.
  The current emitter's `wide_expr` text through the harness's own
  `_generate` is unchanged by this round: 408831 chars, sha256
  `7e9f240c3f40cf0e94ef249fd6fc07bc65f6ec45d974ad20e48baebe17627241`,
  62 `have hblk` runs -- identical to the a20n214/a20n225/a20n226 probes.
  Before the fix, `proof_memory_mb_for_stem` did not exist and
  `_run_lean`'s signature was `(text)` only.
- What landed (prerequisite (b), this doc's locus):
  `formal.lean.proof_memory_mb_for_stem(stem)` is now the ONE table lookup
  (stem -> entry or `LEAN_MEMORY_MB`); `proof_memory_mb(proof_path)` reduces
  a path to its stem and delegates, so there is still exactly one place that
  maps a proof to a ceiling. `formal/x86_64_endtoend_test.py::_run_lean`
  takes `source_path=None` and, when a corpus example is passed, resolves
  `mem_mb` through that lookup and hands it to `run_lean`; both corpus call
  sites pass the example (main's terminates run, `_check`'s value run).
  `None` keeps the `lean_flags` default for synthetic texts a caller/test
  assembles, so every existing one-argument caller is unchanged.
  `_probe_input_independent` deliberately keeps the default `-M` (it is a
  small `native_decide` probe, not the case's generated proof; stated in its
  docstring). Pins (all pure Python, no Lean): the new
  `TestCorpusUsesPerProofCeiling` in
  `test_formal_x86_64_endtoend_memory_ceiling.py` (table entry reaches the
  terminates run at 8192; absent stem stays at `LEAN_MEMORY_MB`; synthetic
  text passes no `mem_mb`; both corpus call sites named by source
  inspection; the value run carries the same ceiling), and
  `test_for_stem_resolver_is_the_one_table_lookup` in
  `TestPerProofMemoryCeiling` (stem and path resolvers agree for a table
  entry and for an absent stem, incl. a directory-qualified path). Before
  the fix these fail at the missing function / one-argument signature.
- Effect to watch, no action taken here: the corpus now runs `wide_recv`
  at its landed 8192 entry instead of 6144, so the next
  `formal-x86-endtoend` run's peak/wall may drift from its recorded
  6.10 GB / `module` class. That is handled only by `--apply-peaks` from a
  PASSED run of at least 2 s; `tools/suite.py --list` still loads and shows
  `formal-x86-endtoend` unchanged (`mem=module`, EXPECTED-FAIL), and no
  memclass was re-classed from a per-proof peak.
- Verification after the change (all under `--gb 8`, no Lean elaboration,
  no stdlib sweep owed -- no compiler or emitter text was touched, and the
  `wide_expr` text sha above is unchanged): targeted run (new corpus pins +
  `TestPerProofMemoryCeiling` + resolver + fresh/policy/table):
  14 ran, 2 failures, exactly the freshness reds above.
  `test_formal_x86_64_endtoend_memory_ceiling` +
  `test_measure_proof_peaks`: 41 ran, OK.
  `python3 test_formal_lean_proof_memory_ceiling.py`: 26 ran, 7 failures --
  the identical set to the a20n225/a20n226 census (`wide_expr` fresh+policy,
  `wide_recv` fresh, `bigbody_proof` fresh, `list_literal_index` fresh, and
  the root both-stems conjunction on both stems); the two new pins pass.
  The one-argument synthetic caller
  `test_a_dead_lean_is_not_reported_as_a_proof`: OK.
- Integrator steps, in order (supersedes the filed next step):
  1. Freeze the emitter and confirm the `wide_expr` text sha256 still
     equals the one recorded above; if it differs, stop. Run the measurement
     ALONE, harness-direct (bare invocation books its own 8 GB reservation,
     inner cap 149 minutes around `lean -M 8192`, 9000 s wall budget):
     `python3 tools/measure_proof_peaks.py wide_expr`. Do not use an outer
     `--minutes 150` wrap; if fleet accounting requires a wrap, use >= 160.
     The harness writes the record itself; never hand-write one.
  2. Rerun `test_wide_expr_record_is_fresh` and
     `test_wide_expr_ceiling_matches_policy` under `--gb 8` and take exactly
     one row via `entry_ceiling_mb(rec)` (prerequisite (a), landed):
     FIT (returncode 0 and ceiling not `None`) -- enter
     `PROOF_MEMORY_MB["wide_expr"]` at that ceiling in `formal/lean.py`,
     update the policy comment so it no longer claims `wide_expr` exceeds
     the ceiling, do not raise `CEILING_MAX_MB`, rerun the policy test
     green (the strict in-table assertion of the filed Acceptance is
     subsumed by the branch-complete policy test on this branch -- see the
     a20n226 round in part 1), then the post-entry corpus verdict decides
     the `formal-x86-endtoend` `expect=` count in part3-part3; only on that
     completed branch is this doc deleted, in the same commit as the entry.
     GAP (returncode 0, ceiling `None`, peak > 6554 MB) or REFUSED
     (returncode != 0, any peak) -- make no `formal/lean.py` table change,
     record peak, `peak - 6554` MB and the % still needed (gap) or
     returncode/`error`/peak (refused) here, close the fit part
     inapplicable per its Acceptance, with part 2 owning the
     gap/reduction. Do not delete this doc or its SPLIT line.
- NOT DONE: the fresh `wide_expr` measurement (step 1, integrator alone);
  the FIT/GAP/REFUSED classification and any `wide_expr` table entry
  (step 2); the post-entry corpus verdict and any `formal-x86-endtoend`
  marker edit (part3-part3). No gate/bootstrap/native/full-check run was
  made.
- 2026-12-14, branch `work/a20n326-formal-x86-endtoend-memory-cei`
  (HEAD `871144688`): BLOCKED, planning round, nothing landed in code.
  The fit/gap decision still cannot be taken without the fresh
  measurement, which remains an integrator run alone and was not started
  here; no `PROOF_MEMORY_MB` value, `CEILING_MAX_MB`, peaks record,
  emitter text, or `tools/suite.py` registration/marker was changed, no
  memclass was re-classed, no record was hand-written, and no Lean peak
  or corpus run was started.
- Ancestor check against master `eea906ce8` (HEAD is its merge-base,
  two commits behind, and those two touch only bug-doc text -- no
  emitter or code): ancestors of BOTH HEAD and master are `b87e0ed60`,
  `b6c731d79`, `c0420eb41`, `46afc719a`, `61864d0e5`, `0caa3bc10`
  (prerequisite (b)) and `4d524a8d6` (its landing). Ancestors of neither
  are `cd50c5232`, `f0a8dc7be`, `fa1ffbddd`, `6cb88fc19`, `27ee7d382`
  and `4d9a7bceb`; nothing above relies on any of those as landed.
- Census re-measured 2026-12-14 under `tools/memslot.py --gb 8` at this
  HEAD: `test_formal_lean_proof_memory_ceiling.py` ran 26 tests, 7
  failures -- the identical named set to the a20n228 census
  (`wide_expr` fresh and policy, `wide_recv` fresh, `bigbody_proof`
  fresh, `list_literal_index` fresh, and the root both-stems conjunction
  on both stems). One detail the earlier census did not record:
  `bigbody_proof`'s committed record is clean (returncode 0, peak
  6246 MB) but its `text_sha256`
  `a09ba53a25105ea3ea53add92272f24bb40dbb11db5f7ad7cd1f3b109af0070f` no
  longer equals the current emitter's
  `1734e7233c7758982df08156a23f96a1952156388f268aa9970eee25ea74dfa9`, so its
  freshness pin is red on fingerprint mismatch while its ceiling-policy
  and table-matches pins pass. The committed `wide_expr` record is
  unchanged (peak 7987 MB, returncode 1, wall 5641.98 s, ran_at
  2026-12-10T11:57:13Z, no `text_sha256`), so no FIT/GAP/REFUSED verdict
  on the current text exists.
- Integrator precondition re-probed 2026-12-14 (harness `_generate`, no
  Lean): the current `wide_expr` text is still 408831 chars, sha256
  `7e9f240c3f40cf0e94ef249fd6fc07bc65f6ec45d974ad20e48baebe17627241`,
  62 `have hblk` runs -- identical to the a20n228 probe, and (per the
  ancestor note above) identical on master. Step 1's sha gate therefore
  still passes at this HEAD.
- Other quick tests this round, all under `--gb 8`:
  `test_formal_x86_64_endtoend_memory_ceiling` 13 ran OK and
  `test_measure_proof_peaks` 28 ran OK (41 combined, as in a20n228);
  eight targeted `test_suite.py` memclass/marker functions (measured-peak
  ratchet, last-run peak log, over-provisioned, debt-line memwhy,
  compiler-job cap, reservation-before-start, expect-count reader,
  doc-status agreement) 56 passed, 0 failed; `tools/suite.py --list`
  loads and still shows `formal-x86-endtoend` at 6.10 GB measured ->
  `module` (24 GB, EXPECTED-FAIL) with 0 over-provisioned jobs. No
  PASSED run of that job was made here, so there is no new measured peak
  and no re-class or `--apply-peaks` is justified.
- Exact next step, unchanged from the a20n228 integrator sequence and
  re-confirmed by the probe above: (1) freeze the emitter, confirm the
  `wide_expr` sha256 still equals the probed value, then run ALONE and
  harness-direct (bare invocation books its own 8 GB reservation; 9000 s
  wall budget under `-M 8192`):
  `python3 tools/measure_proof_peaks.py wide_expr` -- never an outer
  `--minutes 150` wrap (use >= 160 only if fleet accounting requires a
  wrap), and never a hand-written record. (2) Rerun the two `wide_expr`
  freshness/policy pins and take exactly one row via
  `entry_ceiling_mb(rec)`: FIT -- enter `wide_expr` at that ceiling, do
  not raise `CEILING_MAX_MB`, the post-entry corpus verdict then decides
  the marker in part3-part3, and only on that completed branch is this
  doc deleted in the same commit; GAP (clean, peak > 6554 MB) or REFUSED
  (returncode != 0) -- no table change, record the gap or the
  returncode/error here per the Acceptance, part 2 owns the reduction,
  and this doc stays open.
- NOT DONE: the fresh `wide_expr` measurement (step 1, integrator alone);
  the FIT/GAP/REFUSED classification and any `wide_expr` table entry
  (step 2); the post-entry corpus verdict and any `formal-x86-endtoend`
  marker edit (part3-part3). No gate/bootstrap/native/full-check run was
  made.
- CONTROL-STATUS: PARTIAL
