SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part1-part1

# FORMAL x86 endtoend memory ceiling: enter wide_expr in PROOF_MEMORY_MB if its fresh peak fits (fit branch)

Part 1 of `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`
(see its SPLIT line). This is the fit branch of that doc's decision.
Depends on `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1.md`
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

Read the decision through `formal.lean.entry_ceiling_mb(rec)`, not the peak
alone: a REFUSED fresh record (`returncode` != 0) backs no entry whatever its
peak (the part-2 decision, 2026-12-11, stated in the `PROOF_MEMORY_MB` policy
comment in `formal/lean.py`), so it takes the gap branch even when its peak
would derive a ceiling. (Reconciliation added 2026-12-13, a20n226; see Status.)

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
    `formal/lean.py:386-389`), i.e. `formal.lean.entry_ceiling_mb(rec)` for an
    elaborated record; a refused record makes `entry_ceiling_mb` return `None`
    and takes the gap branch instead. Update the comment above it
    (`formal/lean.py:381-385`, which today says only `wide_recv` fits) so it no
    longer claims `wide_expr` exceeds the ceiling. `CEILING_MAX_MB` is not
    raised.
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
  `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`.
  Not started. Gated on the fresh measurement in
  `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1.md`.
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
- 2026-12-13, branch `work/a20n226-formal-x86-endtoend-memory-cei`
  (base `61864d0e5`, equal to master at round start): REAL PARTIAL,
  `CONTROL-STATUS: PARTIAL`. Prerequisite (a) from the a20n225 round
  landed here, adapted to the current tree (not cherry-picked); the
  fit entry itself has NOT landed, because its precondition is still
  red. No `PROOF_MEMORY_MB` value, `CEILING_MAX_MB`,
  `formal/proof_memory_peaks.json` record, emitter text, or
  `tools/suite.py` registration was changed; no memclass was
  re-classed, no record was hand-written, and no Lean peak or corpus
  run was started.
- Ancestor check against this base (prior rounds' pins for this
  locus): LANDED -- the Decision B split (`253aeeff2`, `554be63ef`),
  the harness text fingerprint (`b3b57e5f4`) and freshness check
  (`925df4669`), the shared-simp hoist (`e9c9f0b47`, landed adapted in
  `0106cfa79`), the restored hoisted cost pins (`4054a59d8`), the
  bigbody record and entry (`21bdafe6d`, `e6697b3a0`;
  `PROOF_MEMORY_MB` is now `wide_recv` and `bigbody_proof`, both
  8192), the branch-complete `wide_expr` policy test (part 2's round,
  2026-12-11), and the 2026-12-13 umbrella/sibling reconciliations
  (`7af3f6cf1`, `a9c685882`, `862df32bf`, `b40809b22`, and a20n225's
  `46afc719a` in `61864d0e5`). NOT ancestors, not relied on as landed:
  `f0a8dc7be` (prior round of this doc, one entry reader; adapted
  below against a tree that has since gained the bigbody entry) and
  `cd50c5232` (corpus consults the table; prerequisite (b), NOT
  landed here -- see below), `fa1ffbddd`, and `6cb88fc19`
  (attempted peak run that recorded nothing).
- Precondition re-measured 2026-12-13 before any edit, under
  `tools/memslot.py --gb 8`: `test_wide_expr_record_is_fresh` and
  `test_wide_expr_ceiling_matches_policy` FAIL, both exactly at the
  missing `text_sha256` in `_check_record_fresh`;
  `test_table_matches_the_measured_peaks` passes (3 ran, 2 failures).
  The committed record is still the stale one (peak 7987 MB,
  returncode 1, wall 5641.98 s, `ran_at` 2026-12-10T11:57:13Z, no
  `text_sha256`), so no FIT/GAP/REFUSED verdict on the current text
  exists and the filed branch rules above were not taken from it.
  The current emitter's `wide_expr` text through the harness's own
  `_generate` is unchanged by this round: 408831 chars, sha256
  `7e9f240c3f40cf0e94ef249fd6fc07bc65f6ec45d974ad20e48baebe17627241`,
  62 `have hblk` runs -- identical to the a20n214/a20n225 probes.
- What landed (prerequisite (a), this doc's locus): the entry
  decision now has ONE reading, `formal.lean.entry_ceiling_mb(rec)`
  (elaborated record -> `proof_ceiling_mb(peak)`; refused record ->
  `None` whatever its peak, per the 2026-12-11 part-2 decision), and
  the two readers this doc and the harness own route through it --
  `TestMemoryCeilingTableMatchesRecord.test_wide_expr_ceiling_matches_policy`
  and `tools/measure_proof_peaks.py::registration_line`. Before this,
  both read `proof_ceiling_mb(peak)` alone: measured pre-fix under
  `--gb 8`, a synthetic refused record (peak 5000 MB, returncode 1)
  made `registration_line` print a bogus
  `PROOF_MEMORY_MB["wide_expr"] = 6656 ... register the record`, and a
  fresh refused-but-fitting peak would have been misread as FIT by
  the named test (the exact entry the part-2 decision removed for
  `list_literal_index`). The refused registration line now names
  returncode, peak as reached and `error`, and reports a
  grandfathered entry (e.g. `wide_recv` 8192) unchanged rather than
  re-derived. Pins (all pure Python, no Lean):
  `test_refused_record_backs_no_entry_whatever_its_peak` in
  `test_formal_lean_proof_memory_ceiling.py` (refused 5000 MB -> `None`
  while elaborated 5000 MB -> 6656 and elaborated 7987 MB -> `None`),
  and `test_a_refused_record_backs_no_entry_whatever_its_peak` /
  `test_a_refused_record_leaves_a_grandfathered_entry_unchanged` in
  `test_measure_proof_peaks.py::TestRegistrationVerdict`.
- Prerequisite (b) NOT landed here, deliberately: the corpus still
  does not consult the table (`_run_lean(text)` in
  `formal/x86_64_endtoend_test.py` passes no `mem_mb`, and
  `proof_memory_mb_for_stem` does not exist in `formal/lean.py`;
  both verified still absent 2026-12-13). That is the part3-part3
  line's locus (its post-entry corpus verdict cannot move without
  it), a sibling scope; do not duplicate it in this doc.
- On the filed strict test
  `test_wide_expr_is_in_proof_memory_table`: NOT added, superseding
  the filed Done-when in this one respect. The branch-complete
  policy test above already asserts, on a fresh elaborated fitting
  record, `PROOF_MEMORY_MB.get("wide_expr") == ceiling` plus resolver
  agreement -- it cannot pass while the stem is absent on the fit
  branch, and it goes green on the gap/refused branch with the stem
  absent, which a strict in-table test cannot. Adding the strict test
  now would add a second red whose only green branch is the same fit
  entry, duplicating the policy test (consolidate, do not copy). On
  FIT (below) the policy test green with the entry landed is this
  part's proof; the literal strict test may still be added by the
  integrator in that commit if he wants the filed name, and will
  pass there iff the entry is correct.
- Verification after the change (all under `--gb 8`, no Lean
  elaboration, no stdlib sweep owed -- no compiler/emitter path was
  touched): targeted run (fresh + policy + table-matches + the new
  refused regression + `TestRegistrationVerdict`): 10 ran, 2 failures,
  exactly the fresh/policy reds at the missing `text_sha256` above.
  `python3 test_measure_proof_peaks.py`: 28 ran, OK.
  `python3 test_formal_lean_proof_memory_ceiling.py`: 25 ran, 7
  failures -- the identical set to a20n225's pre-change census
  (`wide_expr` fresh+policy, `wide_recv` fresh, `bigbody_proof`
  fresh, `list_literal_index` fresh, and the root both-stems
  conjunction on both stems); the one new test is the passing
  refused regression. Post-fix synthetic probe: refused `wide_expr`
  5000 MB -> stays out naming returncode 1 and the error; refused
  `wide_recv` -> stays out with its 8192 reported unchanged;
  elaborated `wide_expr` 5000 MB -> still derives 6656.
- Integrator steps, in order (supersedes the filed next step):
  1. Land prerequisite (b) from its sibling line (`cd50c5232`
     adapted: corpus `_run_lean` consults `PROOF_MEMORY_MB` via
     `proof_memory_mb_for_stem`), with its named tests green. Touch
     nothing in `tools/suite.py` in that commit.
  2. Freeze the emitter and confirm the `wide_expr` text sha256
     still equals the one recorded above; if it differs, stop. Run
     the measurement ALONE, harness-direct (bare invocation books
     its own 8 GB reservation, inner cap 149 minutes around
     `lean -M 8192`, 9000 s wall budget):
     `python3 tools/measure_proof_peaks.py wide_expr`. Do not use an
     outer `--minutes 150` wrap; if fleet accounting requires a
     wrap, use >= 160. The harness writes the record itself; never
     hand-write one.
  3. Rerun `test_wide_expr_record_is_fresh` and
     `test_wide_expr_ceiling_matches_policy` under `--gb 8` and take
     exactly one row via `entry_ceiling_mb(rec)`:
     FIT (returncode 0 and ceiling not `None`) -- enter
     `PROOF_MEMORY_MB["wide_expr"]` at that ceiling in
     `formal/lean.py`, update the policy comment so it no longer
     claims `wide_expr` exceeds the ceiling, do not raise
     `CEILING_MAX_MB`, rerun the policy test green, then the
     part3-part3 corpus verdict (module class) decides the
     `expect=` count; only on that completed branch is this doc
     deleted, in the same commit as the entry.
     GAP (returncode 0, ceiling `None`, peak > 6554 MB) or REFUSED
     (returncode != 0, any peak) -- make no `formal/lean.py` table
     change, record peak, `peak - 6554` MB and the % still needed
     (gap) or returncode/`error`/peak (refused) here, close this
     fit part inapplicable per Acceptance, with part 2 owning the
     gap/reduction. Do not delete the hard doc or its SPLIT line.
- NOT DONE: prerequisite (b); the fresh `wide_expr` measurement
  (step 2, integrator alone); the FIT/GAP/REFUSED classification and
  any `wide_expr` table entry (step 3); the post-entry corpus
  verdict and any `formal-x86-endtoend` marker edit (part3-part3).
  No gate/bootstrap/native/full-check run was made.
- 2026-12-14, branch `work/a20n367-formal-x86-endtoend-memory-cei`
  (base `ca8138e93`, equal to master at round start): BLOCKED /
  PLANNING, `CONTROL-STATUS: PARTIAL`. Only this doc's Status changed;
  no `formal/lean.py` table value, `CEILING_MAX_MB`,
  `formal/proof_memory_peaks.json` record, emitter text, or
  `tools/suite.py` registration was touched, no memclass was
  re-classed, no record was hand-written, and no Lean peak or corpus
  run was started. The filed precondition still fails, so per
  Acceptance the fit/gap branches were not taken.
- Ancestor check against this base: every pin the 2026-12-13 round
  marked LANDED is still an ancestor, and prerequisite (b) has since
  landed adapted as `0caa3bc10` (corpus `_run_lean` consults
  `PROOF_MEMORY_MB` via `proof_memory_mb_for_stem`; the original
  `cd50c5232` remains NOT an ancestor -- do not cherry-pick it). The
  sibling part3-part3 planning round `295fa3f87` is also an ancestor.
  Still NOT ancestors: `f0a8dc7be`, `cd50c5232`, `fa1ffbddd`,
  `6cb88fc19`, and the heartbeat lane `87a3cff1a` (scoped
  `HEARTBEAT_BUDGETS` for `list_literal_index`).
- Census re-measured 2026-12-14 under `tools/memslot.py --gb 8`, no
  Lean elaboration: targeted ceiling 6 ran, 4 ok
  (`test_table_matches_the_measured_peaks`,
  `test_freshness_accepts_a_record_of_the_current_text`,
  `test_refused_record_backs_no_entry_whatever_its_peak`,
  `test_for_stem_resolver_is_the_one_table_lookup`), 2 FAIL exactly
  at the missing `text_sha256` (`test_wide_expr_record_is_fresh`,
  `test_wide_expr_ceiling_matches_policy`). Whole ceiling file:
  26 ran, 7 failures, the identical set to the 2026-12-13 census
  (the two `wide_expr` reds, `wide_recv` freshness,
  `bigbody_proof` freshness, `list_literal_index` freshness, and
  both both-stems conjunction stems). Cost pins
  (`test_formal_x86_endtoend_hval_cost_baseline.py`): 2 ran, OK.
  Corpus pins
  (`test_formal_x86_64_endtoend_memory_ceiling.py`, incl.
  `TestCorpusUsesPerProofCeiling`): 13 ran, OK -- prerequisite (b)
  is live, so a future entry would be honoured by the corpus.
  `test_measure_proof_peaks.py`: 28 ran, OK. `tools/suite.py
  --list` exits 0: `formal-x86-endtoend` stays EXPECTED-FAIL,
  `mem=module` (24 GB) on its measured 6.10 GB peak (3.9x), marker
  still "3 of 68"; the eight suite memclass/expect/apply-peaks/debt
  functions ran 52 passed, 0 failed. No re-class: this round
  produced no MEASURED peak from a passed run, and a per-proof peak
  never re-classes the corpus job.
- Freeze probe 2026-12-14 under `--gb 8`, through the harness's own
  `_generate`: `wide_expr` text unchanged -- 408831 chars, sha256
  `7e9f240c3f40cf0e94ef249fd6fc07bc65f6ec45d974ad20e48baebe17627241`,
  62 `have hblk` runs, identical to the 2026-12-13 probes. The
  committed record is still the stale one (peak 7987 MB,
  returncode 1, wall 5641.98 s, `ran_at` 2026-12-10T11:57:13Z, no
  `text_sha256`); `entry_ceiling_mb` on it is `None` by the refused
  rule alone -- identification only, not a GAP verdict.
  `PROOF_MEMORY_MB` is exactly `wide_recv` 8192 and `bigbody_proof`
  8192; `wide_expr` still resolves to the 6144 default. A `ps` walk
  showed no measurement or wide-stem `lean` in flight; load
  averages were ~29/39/30, so the integrator-alone run was not
  started here.
- Integrator steps, in order (supersedes the 2026-12-13 steps; its
  prerequisite (b) is done, above):
  1. Decide the heartbeat lane (`87a3cff1a` adapted, or reject it),
     with its named tests green, BEFORE any corpus verdict; re-probe
     the `wide_expr` sha256 above afterwards rather than trusting
     that lane's "byte-identical" claim. Touch nothing in
     `tools/suite.py` in that commit except prose that lane owns.
  2. Freeze the emitter; confirm the sha256 above still matches, or
     stop. Run the measurement ALONE, harness-direct (bare
     invocation books its own 8 GB reservation, inner cap 149
     minutes around `lean -M 8192`, 9000 s wall budget):
     `python3 tools/measure_proof_peaks.py wide_expr`. No outer
     `--minutes 150` wrap; if fleet accounting requires one, use
     >= 160. The harness writes the record; never hand-write one.
  3. Rerun `test_wide_expr_record_is_fresh` and
     `test_wide_expr_ceiling_matches_policy` under `--gb 8`, take
     exactly one row via `entry_ceiling_mb(rec)`: FIT (returncode 0
     and ceiling not `None`) -- enter
     `PROOF_MEMORY_MB["wide_expr"]` at that ceiling, update the
     policy comment, do not raise `CEILING_MAX_MB`, policy test
     green, then the part3-part3 corpus verdict decides the
     `expect=` count; only on that completed branch is this doc
     deleted, in the same commit as the entry. GAP (returncode 0,
     ceiling `None`, peak > 6554 MB) or REFUSED (returncode != 0,
     any peak) -- no table change, record peak and gap
     (`peak - 6554` MB and % still needed) or
     returncode/`error`/peak here, close this fit part
     inapplicable per Acceptance, part 2 owns the gap/reduction.
- NOT DONE: the heartbeat decision (step 1); the fresh `wide_expr`
  measurement (step 2, integrator alone); the
  FIT/GAP/REFUSED classification and any `wide_expr` table entry
  (step 3); the post-entry corpus verdict and any
  `formal-x86-endtoend` marker edit (part3-part3). No
  stdlib-compile verification was owed (no code changed) and no
  gate/bootstrap/native/full-check run was made.
- CONTROL-STATUS: PARTIAL

- 2026-12-19, step 1 (heartbeat decision) landed on this Linux ELF host:
  master carries the chain-priced `maxHeartbeats` in
  `formal/x86_64_endtoend_test.py` (`_HEARTBEAT_LIMIT` 20000000,
  `_HEARTBEAT_CHUNK` 16, budget `limit * (ceil(emitted steps / 16) + 2)`,
  flat below one unit) instead of the scoped `HEARTBEAT_BUDGETS`
  table from `87a3cff1a`.  `test_formal_x86_endtoend_heartbeat_chunks.py`
  is green (5 text tests + the `ifonly` flat/priced Lean pair at
  40,000 units: flat times out at `isDefEq`, priced elaborates; the
  2 Lean tests were run against the built `lib/*.olean`).  The
  re-probed texts on this tree: `wide_expr` 405806 chars sha256
  `54dc9c2d858b20e7a9c58a7f81f8b7e19a06581d5b7d51e264dd2bf5a16081ea`
  (budget 1200000000) and `list_literal_index` 306165 chars sha256
  `34ab8aa720b4bb56496354ef50bc0904cce0cce22ae298929f4429d775042c12`
  (budget 180000000).  `test_formal_x86_endtoend_hval_cost_baseline.py`
  carries the Linux ELF image pins (Mach-O pins kept separately) and
  is 2/2 OK.  NOT DONE: the fresh `wide_expr` measurement (step 2,
  integrator alone); the FIT/GAP/REFUSED classification and any
  `wide_expr` table entry (step 3); the post-entry corpus verdict and
  any `formal-x86-endtoend` marker edit (part3-part3).  Doc stays open.

- 2026-12-20 update: the post-heartbeat `wide_recv` run on this Linux
  ELF host was stopped by the harness's default wall limit after
  8940.8 s (rc 124, RSS ~5.7 GiB; no record written, no heartbeat or
  memory refusal).  The default 9000 s driver budget is therefore not
  established as sufficient for post-heartbeat stems; the harness now
  takes `--wall-minutes <driver budget>` (`tools/measure_proof_peaks.py`;
  inner memcap one minute less; default 150 unchanged), pinned by
  `test_measure_proof_peaks.py` (31 tests OK).  The fresh `wide_expr`
  alone record, its FIT/GAP/REFUSED decision and the post-entry verdict
  remain owed; doc stays open.
