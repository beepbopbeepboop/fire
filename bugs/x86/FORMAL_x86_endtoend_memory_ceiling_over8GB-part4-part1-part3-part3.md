SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3-part1, FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3-part2, FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3-part3

# FORMAL x86 endtoend memory ceiling: reconcile the formal-x86-endtoend expect= count after wide_expr enters PROOF_MEMORY_MB

Part 3 of `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`
(see its SPLIT line). This is the downstream half of that doc's fit branch,
split out because its input is a corpus verdict this part does not produce.
Depends on part 1 of this SPLIT (the `PROOF_MEMORY_MB["wide_expr"]` entry,
which exists only on the fit branch) and on an integrator-run corpus verdict
(see Goal). Siblings already on disk and NOT repeated here: part 2 of this
SPLIT (the gap branch; if it took effect, this part is inapplicable) and the
measurement doc
`bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1.md`.

## Goal

After `wide_expr` enters `PROOF_MEMORY_MB` at its derived ceiling, make the
`formal-x86-endtoend` `expect=` marker in `tools/suite.py` state the count
the corpus actually produces, so the suite's count-checked anti-rot (a marker
whose stated count disagrees with a run is a FAILURE) cannot silently absorb
the change or falsely shortcut it.

Today the marker (`tools/suite.py:3633-3657`) reads "3 of 68" and names
`wide_expr` (with `wide_recv` and `list_literal_index`) as a per-process
`-M 6144` ceiling case. Whether the count drops, and by how much, is whatever
the corpus run after part 1 reports: `wide_expr` may now elaborate to PROVED
(or PROVED with a counted hole), or still fail for a different reason. Never
derive the new count by arithmetic on the old prose.

## Acceptance

- Preconditions, both required before any edit:
  1. Part 1 of this SPLIT has landed: `PROOF_MEMORY_MB["wide_expr"]` equals
     `proof_ceiling_mb(peak)` for the fresh record, with its strict test green.
     On the gap branch this part is inapplicable: close it with a dated
     Status entry here saying so (peak, derived ceiling `None`, part 2 owns
     the gap) and touch nothing in `tools/suite.py`.
  2. A corpus verdict from the `formal-x86-endtoend` suite job
     (`python3 formal/x86_64_endtoend_test.py`, module class) run by the
     integrator after part 1 landed, quoting its printed `PASS=`/`FAIL=`
     summary and `wide_expr`'s own case verdict. This is a heavy run a light
     worker must not start; if no post-part-1 verdict exists yet, finish
     `CONTROL-STATUS: PARTIAL` naming that exact job under `NOT DONE` and
     make no count guess.
- If the verdict's FAIL count differs from the marker's leading count:
  update only the `formal-x86-endtoend` `expect=` prose in `tools/suite.py`:
  the leading "N of M" count becomes the observed FAIL count (M unchanged
  unless the run's own total changed), and the reason prose is rewritten to
  match the verdict — remove `wide_expr` from the `-M 6144` ceiling list only
  if the run shows that ceiling is no longer its failure mode, and name each
  remaining counted failure's actual reason as the run reported it. Do not
  touch any other test's marker, `mem=`, `memwhy=`, or registration.
- If the verdict's FAIL count is unchanged: make no count change. Record the
  verdict (date, summary line, `wide_expr` case outcome) in a dated Status
  entry here and close this part as verified-no-change.
- Introduce no new `bugs/<doc>.md` citation in the marker prose (a cited doc
  is deleted when its bug is fixed, and `test_suite.py` checks citations
  resolve); keep the existing prose style of naming cases, and run
  `python3 tools/dangling_doc_refs.py --ratchet` only to confirm this change
  added no citation — do not bank unrelated baseline movement in this commit.

## Done when

Test: `tools/suite.py` registry listing for `formal-x86-endtoend` (pure
Python registry load; no Lean, no corpus run; seconds).
Command: `python3 tools/suite.py --list`

Done means: the command exits 0 and its `formal-x86-endtoend` entry shows
`EXPECTED-FAIL` with "expected to fail: <observed-count> of <total>" equal to
the integrator verdict quoted in this doc's Status, and (if the count
changed) no longer lists `wide_expr` as a `-M 6144` ceiling case. The
count-agreement itself is then proved by the gate's own next
`formal-x86-endtoend` run (the checked-count anti-rot), which the integrator
runs; this quick test proves the marker states that verdict and the registry
still loads, which is all a light worker can show without the heavy run.

## Status

- Filed 2026-12-11 by the replan of
  `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`.
  Not started. Gated on part 1 of this SPLIT (fit branch only) and on an
  integrator corpus verdict after it lands.
- Current state verified 2026-12-11: `wide_expr` is not in `PROOF_MEMORY_MB`,
  its only record is stale (7987 MB, no `text_sha256`, 2026-12-10), and the
  marker at `tools/suite.py:3648` reads "3 of 68". `python3 tools/suite.py
  --list` exits 0 and prints that marker verbatim for `formal-x86-endtoend`.
- Exact next step: if part 1 lands the entry, obtain the integrator's
  post-entry corpus verdict, then apply the count/prose rule above exactly
  once and quote the verdict in the commit message.
- 2026-12-13, branch `work/a20n225-formal-x86-endtoend-memory-cei`
  (base `3a5761940`, equal to master at round start): PLANNING round,
  `CONTROL-STATUS: PARTIAL`. No change to `tools/suite.py`,
  `formal/lean.py`, `formal/proof_memory_peaks.json`, or the emitter;
  no memclass re-classed, no record hand-written, no Lean peak or
  corpus run started (both are integrator-owned, below). This entry
  reconciles the landed pins for this doc's locus only (the
  `formal-x86-endtoend` expect= marker) and supersedes the filed
  next step where the prerequisite state has moved.
- Ancestor check against this base (prior rounds' pins): LANDED --
  the Decision B split (`253aeeff2`, `554be63ef`), the harness text
  fingerprint (`b3b57e5f4`) and freshness check (`925df4669`), the
  shared-simp hoist (`e9c9f0b47`, landed adapted in `0106cfa79`),
  the restored hoisted cost pins (`4054a59d8`), the stale record
  itself (`110db3d1a`), the bigbody record and entry (`21bdafe6d`,
  `e6697b3a0`; `PROOF_MEMORY_MB` is now `wide_recv` and
  `bigbody_proof`, both 8192), and the reconciliations of the
  umbrella and sibling stems (`7af3f6cf1`, `a9c685882`, `862df32bf`,
  `b40809b22`/`89021f3c4`). NOT ancestors, not relied on: `fa1ffbddd`
  (the previous round of this doc, on an unlanded branch; adapted
  here, not cherry-picked), `cd50c5232` (corpus consults the table),
  `f0a8dc7be` (single entry reader), and `6cb88fc19` (an attempted
  peak run that recorded nothing: an outer 150-minute wrap ended it
  under load and the hoist changed the text mid-run).
- Current state re-measured 2026-12-13 (all quick tests under
  `tools/memslot.py --gb 8`; no Lean elaboration): the current
  emitter's `wide_expr` text through the harness's own `_generate`
  is 408831 chars, sha256
  `7e9f240c3f40cf0e94ef249fd6fc07bc65f6ec45d974ad20e48baebe17627241`
  (identical to the umbrella and sibling probes), with 62
  `have hblk` runs. The committed `wide_expr` record is still the
  stale one (peak 7987 MB, returncode 1, wall 5641.98 s, `ran_at`
  2026-12-10T11:57:13Z, no `text_sha256`), so part 1 of this SPLIT
  has NOT landed: `PROOF_MEMORY_MB` has no `wide_expr` entry and
  `proof_ceiling_mb(7987)` being `None` is identification only,
  not a gap verdict on the current text. The marker is unchanged:
  registration at `tools/suite.py:3951`, expect= prose at `:3966`
  reading "3 of 68" and naming `wide_expr` under `-M 6144`.
- Named test verdicts (2026-12-13, under `--gb 8`):
  `python3 tools/suite.py --list` exits 0 and prints
  `formal-x86-endtoend` as EXPECTED-FAIL, `mem=module`, peak
  6.10 GB -> module (24 GB, 3.9x), "3 of 68" verbatim -- this
  doc's Done-when test, proving only that the registry loads and
  the marker is untouched. Targeted ceiling tests
  (`test_wide_expr_record_is_fresh`,
  `test_wide_expr_ceiling_matches_policy`,
  `test_freshness_accepts_a_record_of_the_current_text`,
  `test_table_matches_the_measured_peaks`): 2 ok, 2 FAIL exactly
  at the missing `text_sha256`, as designed. Whole ceiling file:
  24 ran, 7 failures -- the two `wide_expr` reds plus sibling
  stems (`wide_recv` freshness, `bigbody_proof` and
  `list_literal_index` freshness, both root-conjunction stems);
  not this part's locus. Cost pins
  (`test_formal_x86_endtoend_hval_cost_baseline.py`): 2/2 OK.
  Suite memclass ratchet checks in `test_suite.py` (class covers
  measured peak, over-provisioning empty, `--apply-peaks` trusts
  only PASSED runs of at least 2 s, debt-line reasons,
  reservation): PASS. The whole `test_suite.py` exits 1 on
  unrelated pre-existing sections (budgets literals, disabled
  naming, estate, formal doc index); no memclass section failed.
  That census stands as measured -- never re-class
  `formal-x86-endtoend` from a per-proof peak, and never re-class
  any memclass without a measured peak from a PASSED >=2 s run
  via `--apply-peaks`.
- Preconditions, both still NOT met, so no count is guessed and
  `tools/suite.py` is untouched:
  1. Part 1 (fit entry) has not landed, per above. The GAP branch
     of Acceptance precondition 1 also cannot be taken yet: it
     needs a fresh record's peak and derived ceiling `None`.
  2. No post-entry corpus verdict exists or can exist on this
     tree. Two prerequisites named by the `fa1ffbddd` round are
     re-verified still open here (sibling scopes, do not
     duplicate in this doc): (a) no single entry reader --
     `registration_line` in `tools/measure_proof_peaks.py:406`
     still decides by `proof_ceiling_mb(peak)` alone, and a
     synthetic refused record (peak 5000 MB, returncode 1) still
     prints a bogus `PROOF_MEMORY_MB["wide_expr"] = 6656`
     registration; (b) the corpus does not consult the table --
     `_run_lean(text)` at `formal/x86_64_endtoend_test.py:5338`
     calls `run_lean` at `:5385` with no `mem_mb`, and neither
     `entry_ceiling_mb` nor `proof_memory_mb_for_stem` exists in
     `formal/lean.py`, so a corpus run taken today would still
     launch `wide_expr` (and `wide_recv`) at `-M 6144` and would
     prove nothing about a post-entry count. A `ps` walk at
     check time showed no measurement in flight.
- Integrator steps, in order (supersedes the filed next step):
  1. Land the two prerequisites from their sibling branches
     (`cd50c5232` consult, `f0a8dc7be` entry reader), adapted to
     the then-current tree, with their named tests green. Touch
     nothing in `tools/suite.py` in that commit.
  2. Freeze the emitter and confirm the `wide_expr` text sha256
     still equals the one recorded above; if it differs, stop.
     Run the measurement ALONE, harness-direct (bare invocation
     books its own 8 GB reservation, inner cap 149 minutes around
     `lean -M 8192`, 9000 s wall budget):
     `python3 tools/measure_proof_peaks.py wide_expr`. Do not use
     an outer `--minutes 150` wrap (the `6cb88fc19` cautionary
     case); if fleet accounting requires a wrap, use >= 160.
     The harness writes the record itself; never hand-write one.
  3. Rerun the two `wide_expr` ceiling tests under `--gb 8` and
     take exactly one row: FIT (returncode 0 and
     `proof_ceiling_mb(peak)` not `None`) -- part 1 enters
     `PROOF_MEMORY_MB["wide_expr"]` at that ceiling, then step 4.
     GAP (returncode 0, ceiling `None`, peak > 6554 MB) or
     REFUSED (returncode != 0, backs no entry whatever its peak)
     -- record peak and derived ceiling here, touch nothing in
     `tools/suite.py`, and close this part inapplicable per
     Acceptance precondition 1, with the gap part owning the
     reduction.
  4. FIT only: the integrator's targeted corpus verdict
     `python3 tools/suite.py formal-x86-endtoend` (module class,
     `proofs` bucket), quoting date, the printed summary,
     `wide_expr`'s own case outcome, and the marker's leading
     count at the time. Any peak drift is handled only via
     `--apply-peaks` from a PASSED >=2 s run; this part makes no
     `mem=`/`memwhy=` change.
  5. Then this part takes exactly one branch off that verdict:
     FAIL count still 3 -- verified-no-change, recorded here.
     FAIL count changed -- edit only the expect= prose (leading
     count, drop `wide_expr` from the `-M 6144` list only if the
     verdict shows that is no longer its failure mode, name each
     remaining failure's reported reason, no new citation), then
     `python3 tools/suite.py --list` must show the new count and
     the dangling-refs ratchet must show zero new citations.
     Only on that completed branch is this doc deleted, in the
     same commit as the marker change.
- NOT DONE: landing prerequisites 1(a)-1(b); the fresh
  `wide_expr` measurement (step 2, integrator alone); the
  FIT/GAP/REFUSED classification and part 1 entry (step 3); the
  post-entry corpus verdict (step 4); any marker edit (step 5).
  No stdlib-compile verification was owed beyond these quick
  tests (no code changed), and no gate/bootstrap/native/
  full-check run was made.
- CONTROL-STATUS: PARTIAL
- 2026-12-14, branch `work/a20n344-formal-x86-endtoend-memory-cei`
  (base `44d42886e`, HEAD == master at round start): PLANNING round,
  `CONTROL-STATUS: PARTIAL`. No change to `tools/suite.py`,
  `formal/lean.py`, `formal/x86_64_endtoend_test.py`,
  `formal/proof_memory_peaks.json` or the emitter; no memclass
  re-classed, no record hand-written, no Lean peak or corpus run
  started (both integrator-owned). This entry supersedes the
  2026-12-13 entry above only where the prerequisite state has
  moved, and records the heartbeat sequencing that entry lacked.
- Prerequisites (a) and (b) have now LANDED (both were open in the
  2026-12-13 entry; ancestor-checked against this base): (a)
  `b6c731d79`/`c0420eb41` -- `formal.lean.entry_ceiling_mb`
  (`formal/lean.py:447`) is the one record reading, and
  `registration_line` consults it at
  `tools/measure_proof_peaks.py:433`; the 2026-12-13 synthetic
  refused record (peak 5000 MB, returncode 1) now yields `None`,
  not the bogus 6656 registration line (an elaborated 5000 MB
  record still derives 6656). (b) `0caa3bc10` (land `4d524a8d6`)
  -- `proof_memory_mb_for_stem` (`formal/lean.py:517`) is the one
  table lookup and the corpus `_run_lean(text, source_path)`
  resolves `mem_mb` by stem (`formal/x86_64_endtoend_test.py:5361`),
  both corpus call sites passing the example (`:5419`, `:5535`).
  The original `cd50c5232`/`f0a8dc7be` are still NOT ancestors:
  the adapted landings above are the landed ones, do not
  cherry-pick the originals.
- Part 1 of this SPLIT has still NOT landed, so precondition 1
  fails on the fit branch, and the gap branch cannot be taken
  either (it needs a fresh elaborated record whose derived
  ceiling is `None`): `PROOF_MEMORY_MB` is exactly `wide_recv`
  8192 and `bigbody_proof` 8192 (`formal/lean.py:405`),
  `wide_expr` still resolves to the 6144 default, and its
  committed record is unchanged (peak 7987 MB, returncode 1,
  `ran_at` 2026-12-10T11:57:13Z, no `text_sha256`);
  `entry_ceiling_mb` on it is `None` by the refused rule alone,
  identification only, not a gap verdict. The current emitter's
  `wide_expr` text, regenerated through the harness `_generate`
  under `--gb 8`, is unchanged from the 2026-12-13 probe: 408831
  chars, sha256
  `7e9f240c3f40cf0e94ef249fd6fc07bc65f6ec45d974ad20e48baebe17627241`,
  62 `have hblk` runs -- the integrator freeze-confirm step
  passes on this base today, but must be re-probed after any
  further emitter change, heartbeat included.
- Heartbeat sequencing (new): `87a3cff1a` (scoped
  `HEARTBEAT_BUDGETS`, `list_literal_index` at 80000000, suite
  prose for that stem updated, count stated to stay 3) is still
  NOT an ancestor of this base. It must be landed/adapted or
  rejected BEFORE the corpus verdict, not between the verdict
  and this part's marker edit: an emitter change in between
  makes the verdict stale for the affected stem (count and
  reported reason alike). Its commit claims `wide_expr` text
  byte-identical under it; re-probe the sha256 above after
  adapting it rather than trusting that claim.
- Named test verdicts (2026-12-14, under `tools/memslot.py
  --gb 8`; no Lean elaboration): `python3 tools/suite.py --list`
  exits 0, `formal-x86-endtoend` EXPECTED-FAIL, `mem=module`,
  peak 6.10 GB -> module (24 GB, 3.9x), marker at
  `tools/suite.py:4017` still "3 of 68" naming `wide_expr` and
  `wide_recv` under `-M 6144` and `list_literal_index` under the
  wall/heartbeat bound -- this doc's Done-when test, proving
  only that the registry loads and the marker is untouched.
  Targeted ceiling tests (6 ran): 4 ok
  (`test_freshness_accepts_a_record_of_the_current_text`,
  `test_table_matches_the_measured_peaks`,
  `test_refused_record_backs_no_entry_whatever_its_peak`,
  `test_for_stem_resolver_is_the_one_table_lookup` -- the (a)
  and (b) pins), 2 FAIL exactly at the missing `text_sha256`
  (`test_wide_expr_record_is_fresh`,
  `test_wide_expr_ceiling_matches_policy`), as designed. Whole
  ceiling file: 26 ran, 7 failures, the identical set to the
  2026-12-13 census (the two `wide_expr` reds, `wide_recv`
  freshness, `bigbody_proof` and `list_literal_index`
  freshness, and both `test_over8gb_root_both_stems_elaborate_and_fit`
  stems); sibling loci, not this part's. A `ps` walk showed no
  `measure_proof_peaks` or wide-stem `lean` in flight. Suite
  targeted sections (expect-count reader, expect-doc existence,
  class covers measured/last-run peak, over-provisioning,
  `--apply-peaks` trust rule, debt-line reasons) under `--gb 8`:
  44 passed, 0 failed -- the marker's stated count is still
  readable by the checker and `formal-x86-endtoend`'s `module`
  class still covers its measured peak with its debt reason
  intact (targeted sections only; no whole-file
  `test_suite.py` verdict is claimed here, and count AGREEMENT
  with a run remains unproved until step 4).
- Preconditions, both still NOT met, so no count is guessed and
  `tools/suite.py` is untouched:
  1. Part 1 (fit entry) has not landed, per above; the gap
     branch likewise cannot be taken without a fresh record.
  2. No post-entry corpus verdict exists or can exist on this
     tree (no entry, and no `build/suite.log` in this worktree).
     A corpus run taken today would still launch `wide_expr`
     at `-M 6144` (it has no entry) and would prove nothing
     about a post-entry count -- prerequisite (b) is landed,
     so it WOULD honour an entry the moment one exists.
- Integrator steps, in order (supersedes the 2026-12-13 steps;
  its steps 1(a)-1(b) are done, above):
  1. Decide the heartbeat lane (`87a3cff1a` adapted, or reject
     it), with its named tests green; re-probe the `wide_expr`
     sha256 above afterwards. Touch nothing in `tools/suite.py`
     in that commit except any prose that lane itself owns.
  2. Freeze the emitter; confirm the sha256 above. Run the
     measurement ALONE, harness-direct (bare invocation books
     its own 8 GB reservation, inner cap 149 minutes around
     `lean -M 8192`, 9000 s wall budget):
     `python3 tools/measure_proof_peaks.py wide_expr`. No outer
     `--minutes 150` wrap; if fleet accounting requires one,
     use >= 160. The harness writes the record; never hand-write.
  3. Rerun the two `wide_expr` ceiling tests under `--gb 8`,
     take exactly one row via `entry_ceiling_mb(rec)`: FIT
     (rc 0, ceiling not `None`) -- part 1 enters
     `PROOF_MEMORY_MB["wide_expr"]` at that ceiling, policy test
     green, part 1 doc deleted in that commit; then step 4.
     GAP (rc 0, ceiling `None`, peak > 6554 MB) or REFUSED
     (rc != 0, backs no entry) -- record peak/derived ceiling
     here, touch nothing in `tools/suite.py`, close this part
     inapplicable per Acceptance precondition 1.
  4. FIT only: `python3 tools/suite.py formal-x86-endtoend`
     (module class), quoting date, printed PASS/FAIL summary,
     EACH counted failure's own case verdict and reported
     reason as run (`wide_expr`, `wide_recv`,
     `list_literal_index`), and the marker's leading count at
     the time -- on the same frozen tree, heartbeat decision
     included. Any peak drift only via `--apply-peaks` from a
     PASSED >=2 s run (`formal-x86-endtoend` stays `module`
     on its measured job peak; never re-class it, or any job,
     from a per-proof peak).
  5. Then this part takes exactly one branch off that verdict:
     FAIL count still 3 -- no count change, record the verdict
     here and close as verified-no-change. FAIL count changed
     -- edit only the `formal-x86-endtoend` expect= prose
     (leading count, drop `wide_expr` from the `-M 6144` list
     only if the verdict shows that is no longer its failure
     mode, name each remaining failure's reported reason, no
     new citation), `--list` must show the new count, the
     dangling-refs ratchet must show zero new citations, and
     this doc is deleted in the same commit.
- NOT DONE: the heartbeat decision (step 1); the fresh
  `wide_expr` measurement (step 2, integrator alone); the
  FIT/GAP/REFUSED classification and part 1 entry (step 3);
  the post-entry corpus verdict (step 4); any marker edit
  (step 5). No stdlib-compile verification was owed beyond
  these quick tests (no code changed), and no gate/bootstrap/
  native/full-check run was made.
- CONTROL-STATUS: PARTIAL

- 2026-12-19, step 1 (heartbeat decision) landed on this Linux ELF
  host: master carries the chain-priced `maxHeartbeats` in
  `formal/x86_64_endtoend_test.py` (budget
  `_HEARTBEAT_LIMIT * (ceil(emitted steps / 16) + 2)`, flat below one
  unit), superseding `87a3cff1a`'s scoped table.
  `test_formal_x86_endtoend_heartbeat_chunks.py` is green (5 text
  tests + the Lean flat/priced pair on `ifonly` at 40,000 units).
  Re-probed texts differ from the 2026-12-14 figures as expected:
  `wide_expr` 405806 chars sha256
  `54dc9c2d858b20e7a9c58a7f81f8b7e19a06581d5b7d51e264dd2bf5a16081ea`
  (not byte-identical to the pre-heartbeat 408831, because the ELF
  GOT-call leaf arms and the priced budget line change the emission)
  and `list_literal_index` 306165 chars sha256
  `34ab8aa720b4bb56496354ef50bc0904cce0cce22ae298929f4429d775042c12`.
  The cost baseline (`test_formal_x86_endtoend_hval_cost_baseline.py`)
  is 2/2 OK with per-host-format image pins.
  NOT DONE: the fresh `wide_expr` measurement (step 2, integrator
  alone); the FIT/GAP/REFUSED classification and part 1 entry (step
  3); the post-entry corpus verdict (step 4); any marker edit (step
  5).  Doc stays open.
