SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1-part1

# FORMAL x86 endtoend memory ceiling: record the peak of the split wide_expr text (integrator run)

Part 1 of `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1.md`
(see its SPLIT line). Siblings already on disk and NOT repeated here:
the shared-simp hoist (landed 2026-12-12 as `SIMP_HOIST` in
`formal/x86_64_endtoend_test.py`, its doc deleted with the fix; it was gated
on the peak missing the fit line) and
`bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md` (the fit
decision: `PROOF_MEMORY_MB` entry or gap record).

## Goal

The split text of `wide_expr` (`CHAIN_BLOCK = {"wide_expr": 16}`, 525225 chars) has
never been measured. Its only remaining step is the Lean peak run, and the code for
it is already committed. Commit a fresh `wide_expr` record in
`formal/proof_memory_peaks.json` that carries the split text's `text_sha256`.

This part is NOT a light-worker part. The run is about 2 hours wall at 8 GB under
`tools/memslot.py`, and a worker must not start it (CLAUDE.md, verification policy).
The worker's job is to stop with `CONTROL-STATUS: PARTIAL` and name the run under
`NOT DONE`, so the integrator runs it alone. The worker may also run the cheap
freshness test below to show the current state.

## Acceptance

- `formal/proof_memory_peaks.json` has a `wide_expr` record written by
  `python3 tools/measure_proof_peaks.py wide_expr` on the current tree, with
  `peak_rss_mb`, `returncode`, `wall_s`, `ran_at` and `text_sha256` all from that run.
- The run started on a tree whose emitter produces the split text (the commits
  `253aeeff2` and `554be63ef` and everything after them). Check the text fingerprint
  before the run: `text_sha256` in the new record must equal the sha256 of the text the
  current emitter gives for `wide_expr`, which the freshness test computes.
- The run is alone, under the memslot wrapper (`--minutes 150`), not in a batch.
- The doc's Status records the peak and `peak - 6554` MB. The fit decision itself
  belongs to part 3 (`…-part4-part1-part3`), not here.
- No change to `formal/lean.py` (`PROOF_MEMORY_MB`, `CEILING_MAX_MB`) and no change
  to `formal/x86_64_endtoend_test.py` in this part.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py::TestMemoryCeilingTableMatchesRecord::test_wide_expr_record_is_fresh`
(pure Python, no Lean run, about 3 s for the whole file).
Command: `python3 test_formal_lean_proof_memory_ceiling.py`

It is red on the current record, which predates the fingerprint field (verified
2026-12-11). It goes green only when the integrator's record is committed. A record
that is fresh by `ran_at` alone does not count: the test compares `text_sha256`.

## Status

- Filed 2026-12-11 by the replan of
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1.md`.
  The only missing step is the heavy measurement. Everything else (text split,
  fingerprint field, freshness test) is already committed, so no further code part
  is needed before the run.
- Current state (2026-12-11, `python3 test_formal_lean_proof_memory_ceiling.py`):
  `test_wide_expr_record_is_fresh` fails because the `wide_expr` record has no
  `text_sha256`. Its peak 7987 MB is the pre-split text and says nothing about the
  split text. Needed for the fit: peak <= 6554 MB.
- Exact next step (integrator): `python3 tools/memslot.py --gb 8 --minutes 150 --label
  wide-expr-split -- python3 tools/measure_proof_peaks.py wide_expr`, alone. Then
  rerun the freshness test, commit the record, and record the peak here. If the
  peak is above 6554 MB, part 2 (hoist) runs next; if it fits, part 3 runs.
- 2026-12-13 (branch `work/a20n214-formal-x86-endtoend-memory-cei`,
  base `fd4bccb8b`): PLANNING round, PARTIAL. No Lean peak run was
  started here, no record was hand-written, and no memclass, ceiling
  (`PROOF_MEMORY_MB`/`CEILING_MAX_MB` in `formal/lean.py`), or emitter
  (`formal/x86_64_endtoend_test.py`) change was made. The sole
  remainder is the integrator-owned alone measurement below; this
  entry supersedes the filed next step and the filed 525225-char
  figure where they conflict with the reconciliations in the
  umbrella doc and in `…-part4-part1-part1` (both 2026-12-13), and
  this doc's locus stays inside that reconciliation: the split-text
  record only, with the fit decision still belonging to part 3.
- Ancestor check against this base (prior rounds' pins for this
  locus): LANDED here -- the Decision B split (`253aeeff2`,
  `554be63ef`; `CHAIN_BLOCK = {"wide_expr": 16}`), the harness text
  fingerprint (`b3b57e5f4`) and freshness check (`925df4669`), the
  shared-simp hoist (`e9c9f0b47`, landed adapted in `0106cfa79`;
  `SIMP_HOIST = frozenset({"wide_expr"})`), the restored hoisted
  cost pins (`4054a59d8`), the stale record itself (`110db3d1a`),
  and the 2026-12-13 reconciliations (`7af3f6cf1` umbrella,
  `a9c685882` parent). NOT ancestors, not relied on: `ed7ef41d2`
  (this doc's pin restore, superseded on master by `4054a59d8`),
  `9b992f100` (pre-hoist preflight; its fingerprint describes text
  the hoist replaced), and `6cb88fc19` (an attempted peak run that
  recorded nothing: an outer 150-minute wrap ended it at ~148
  minutes under fleet load and the hoist changed the text mid-run).
- Current state re-measured 2026-12-13 (quick tests only, each under
  `tools/memslot.py --gb 8`; no Lean elaboration): the current
  emitter's `wide_expr` text through the harness's own `_generate`
  is 408831 chars (the filed 525225 is the pre-hoist split text),
  sha256 `7e9f240c3f40cf0e94ef249fd6fc07bc65f6ec45d974ad20e48baebe17627241`
  -- identical to the parent and umbrella probes -- with 62
  `have hblk` runs. The committed `wide_expr` record is still the
  stale one (peak 7987 MB, returncode 1, wall 5641.98 s, `ran_at`
  2026-12-10T11:57:13Z, no `text_sha256`/`error` fields), so it pins
  nothing about the current text. `PROOF_MEMORY_MB` has no
  `wide_expr` entry, correctly for this part.
- Named test verdicts (2026-12-13, under `--gb 8`):
  `python3 test_formal_lean_proof_memory_ceiling.py`: 21 ran, 6
  failures -- `test_wide_expr_record_is_fresh` and
  `test_wide_expr_ceiling_matches_policy` fail on the missing
  fingerprint exactly as designed (this doc's Done-when), and the
  other failures are sibling/root conjunctions
  (`test_list_literal_index_record_is_fresh`,
  `test_bigbody_record_is_fresh`, and both stems of
  `test_over8gb_root_both_stems_elaborate_and_fit`), not this
  part's locus. Cost pins
  (`test_formal_x86_endtoend_hval_cost_baseline.py`): 2/2 OK, the
  `wide_expr` pin matching the 408831 chars above. Targeted suite
  memclass/`--apply-peaks` checks in `test_suite.py` (measured-peak
  coverage, over-provisioning, `--apply-peaks` trusts only PASSED
  runs of at least 2 s, debt-line reasons, reservation): 62 pass,
  0 fail. The suite census still shows the whole-corpus
  `formal-x86-endtoend` job at 6.10 GB measured -> `module` (24 GB,
  3.9x); that class stands as measured and is a different
  measurement from the per-proof peak below -- never re-class it
  from this part, and never re-class any memclass without a
  measured peak from a PASSED >=2 s run via `--apply-peaks`.
- Integrator steps, in order (supersedes the filed step above; the
  measurement must run ALONE on the box, never in a batch):
  1. Freeze the emitter. Regenerate the `wide_expr` text and confirm
     its sha256 still equals the one recorded above; if it differs,
     stop -- a record written for other text is stale on arrival.
  2. Run the harness directly (bare invocation is correct: it books
     its own 8 GB reservation, wraps `lean -M 8192` at `--minutes
     149`, and carries a 9000 s wall budget):
     `python3 tools/measure_proof_peaks.py wide_expr`.
     Do NOT use the filed outer `--minutes 150` memslot wrap: an
     outer wrap's wall limit kills the run mid-elaboration
     (`6cb88fc19` is the cautionary case). If fleet accounting
     requires an outer wrap, its minutes must exceed 149 plus setup
     (>= 160), never 150.
  3. The harness writes the `wide_expr` record into
     `formal/proof_memory_peaks.json` itself (schema-validated). A
     wall-killed or peak-less run records nothing -- never
     hand-write a record. On success, note its peak, `peak - 6554`
     MB, returncode/error, wall time, `ran_at`, and `text_sha256`.
  4. No ceiling or emitter change in this part: do not edit
     `PROOF_MEMORY_MB` or raise `CEILING_MAX_MB` (the fit decision
     is part 3's, on a fresh record only), and do not touch
     `formal/x86_64_endtoend_test.py`.
  5. Verify under `tools/memslot.py --gb 8`:
     `python3 test_formal_lean_proof_memory_ceiling.py` -- the two
     `wide_expr` failures above turn green in either branch
     (sibling-stem failures may remain; do not claim the whole file
     green), and the cost-baseline pins stay 2/2. This part owed
     no stdlib-compile verification beyond these quick tests (no
     code changed), and no gate/bootstrap/native/full-check run.
  6. When step 5 shows both `wide_expr` tests green, delete this
     doc in the same commit as the record, record the peak here
     first, and run `python3 tools/dangling_doc_refs.py --ratchet`
     to zero new citations.
- 2026-12-14 (branch `work/a20n285-formal-x86-endtoend-memory-cei`,
  base `6de773074` = master at round start): PLANNING round 2,
  blocked on the integrator measurement. No Lean peak run was
  started here, no record was hand-written, and no memclass,
  ceiling (`PROOF_MEMORY_MB`/`CEILING_MAX_MB`), or emitter change
  was made. This entry supersedes the a20n214 ancestor list and
  census counts where they conflict; the integrator sequence in
  the a20n214 entry above stands unchanged.
- Ancestor check vs master (`git merge-base --is-ancestor <h>
  master`): prerequisites (a) and (b) LANDED -- (a) `entry_ceiling_mb`
  (`b6c731d79`/`c0420eb41`) and (b) corpus per-stem ceiling
  (`0caa3bc10`/`4d524a8d6`) are ancestors of `6de773074` and both
  landed 2026-12-13 after this doc's a20n214 commit (`862df32bf`,
  22:26 -0800 vs 22:53/22:58 -0800), so neither was in that entry's
  list. The pins it listed were re-checked and are still
  ancestors (`253aeeff2`, `554be63ef`, `b3b57e5f4`, `925df4669`,
  `e9c9f0b47`/`0106cfa79`, `4054a59d8`, `110db3d1a`, `7af3f6cf1`,
  `a9c685882`); `cd50c5232`, `ed7ef41d2`, `9b992f100` and
  `6cb88fc19` are still not ancestors and still not relied on.
- New since a20n214 on master: `fe31d846e` (a20n255, dead
  `_step_simp` removal in the emitter file) and `b40809b22`
  (a20n216, `wide_recv` pin). The `wide_expr` text probe through
  the harness's own `_generate` is unchanged by them: 408831
  chars, sha256
  `7e9f240c3f40cf0e94ef249fd6fc07bc65f6ec45d974ad20e48baebe17627241`,
  62 `have hblk`, 1736 `all_goals sorry` -- identical to the
  a20n214 probe, so the integrator freeze-check target above is
  unchanged. The committed `wide_expr` record is still the stale
  one (7987 MB, returncode 1, wall 5641.98 s, `ran_at`
  2026-12-10T11:57:13+00:00, no `text_sha256`);
  `entry_ceiling_mb(rec)` is `None` for it and `wide_expr` is
  absent from `PROOF_MEMORY_MB` (table: `wide_recv`/`bigbody_proof`
  8192), correctly for this part.
- Named test verdicts re-measured 2026-12-14 at base `6de773074`,
  each under `tools/memslot.py --gb 8`:
  `python3 test_formal_lean_proof_memory_ceiling.py`: 26 ran, 7
  failures -- `test_wide_expr_record_is_fresh` and
  `test_wide_expr_ceiling_matches_policy` on the missing
  fingerprint exactly as designed (this doc's Done-when), plus
  sibling/root conjunctions (`test_bigbody_record_is_fresh`,
  `test_list_literal_index_record_is_fresh`,
  `test_wide_recv_record_is_fresh`, and both stems of
  `test_over8gb_root_both_stems_elaborate_and_fit`). This is the
  identical set to the parent doc's 2026-12-13 census and
  supersedes a20n214's 21-ran/6-failure count (pre-(a)/(b) test
  file). Cost pins
  (`test_formal_x86_endtoend_hval_cost_baseline.py`): 2/2 OK.
  Corpus-memory pins
  (`test_formal_x86_64_endtoend_memory_ceiling.py`): 13/13 OK --
  prerequisite (b)'s pin, first recorded in this doc this round.
  `python3 tools/suite.py --list` exits 0 and still shows
  `formal-x86-endtoend` at 6.10 GB measured -> `module` (24 GB,
  3.9x) with 0 over-provisioned jobs: no re-class made (no
  MEASURED peak from a PASSED >=2 s run was taken here, and a
  per-proof peak never backs a memclass). A `ps` walk showed no
  `measure_proof_peaks`/`lean` `wide_expr` run in flight.
  `python3 tools/dangling_doc_refs.py --ratchet` exits 0 before
  and after this entry (no new citations).
- With (a) landed, the fit reading on a fresh record is the one
  entry rule: `entry_ceiling_mb(rec)` not `None` (returncode 0
  and peak <= 6554 MB); the entry itself remains part 3's, not
  this part's. NOT DONE: the integrator-alone bare-harness run
  `python3 tools/measure_proof_peaks.py wide_expr` (outer wrap
  only at >= 160 minutes if fleet accounting requires one), its
  harness-written record, and the `peak - 6554` MB note. Doc
  stays open.
- 2026-12-14 (branch `work/a20n343-formal-x86-endtoend-memory-cei`,
  base `b56e702f0`, master `44d42886e` at measurement): PLANNING
  round 3, blocked on the integrator measurement. No Lean peak run
  was started here, no record was hand-written, and no memclass,
  ceiling, or emitter change was made. This entry adds only the
  new facts below; the a20n214 integrator sequence and the a20n285
  fit reading stand unchanged, and this entry supersedes their
  ancestor lists and census counts where they conflict.
- Ancestor check vs master `44d42886e` (`git merge-base
  --is-ancestor <h> master`): every prior pin for this locus is
  still an ancestor (`253aeeff2`, `554be63ef`, `b3b57e5f4`,
  `925df4669`, `e9c9f0b47`/`0106cfa79`, `4054a59d8`, `110db3d1a`,
  `7af3f6cf1`, `a9c685882`, `862df32bf`, prerequisites (a)
  `b6c731d79`/`c0420eb41` and (b) `0caa3bc10`/`4d524a8d6`,
  `fe31d846e`, `b40809b22`, and round-2 base `6de773074`);
  `cd50c5232`, `ed7ef41d2`, `9b992f100` and `6cb88fc19` are still
  not ancestors and still not relied on. Branch base `b56e702f0`
  is an ancestor of master (master is that base plus `44d42886e`).
  New since round 2: 154 commits in `6de773074..master`, but the
  diff over this locus (`formal/proof_memory_peaks.json`,
  `formal/lean.py`, `formal/x86_64_endtoend_test.py`, the three
  named test files, `tools/measure_proof_peaks.py`) is empty; the
  only locus-adjacent churn is `tools/suite.py`, six unrelated
  `disabled=` removals (modcache, itcursor, pydiff-ratchet,
  globcompiled, coro-nested-capture, module-globals-compiled),
  none touching the `formal-x86-endtoend` row.
- Freeze target unchanged at the new base: the `wide_expr` text
  through the harness's own `_generate` is still 408831 chars,
  sha256 `7e9f240c3f40cf0e94ef249fd6fc07bc65f6ec45d974ad20e48baebe17627241`,
  62 `have hblk`, 1736 `all_goals sorry`. The committed record is
  still the stale one (7987 MB, returncode 1, wall 5641.98 s,
  `ran_at` 2026-12-10T11:57:13+00:00, no `text_sha256`);
  `entry_ceiling_mb(rec)` is `None` and `wide_expr` is absent from
  `PROOF_MEMORY_MB`, correctly for this part.
- Named test verdicts re-measured 2026-12-14 at base `b56e702f0`,
  each under `tools/memslot.py --gb 8`:
  `test_formal_lean_proof_memory_ceiling.py`: 26 ran, 7 failures --
  the identical set to round 2 (`test_wide_expr_record_is_fresh`,
  `test_wide_expr_ceiling_matches_policy`, `test_bigbody_record_is_fresh`,
  `test_list_literal_index_record_is_fresh`,
  `test_wide_recv_record_is_fresh`, and both stems of
  `test_over8gb_root_both_stems_elaborate_and_fit`). Cost pins
  (`test_formal_x86_endtoend_hval_cost_baseline.py`): 2/2 OK.
  Corpus-memory pins
  (`test_formal_x86_64_endtoend_memory_ceiling.py`): 13/13 OK.
  Targeted `test_suite.py` memclass checks (every compiler job
  capped, reservation before start, exclusive reserves its class,
  class covers measured peak and last-run peak, over-provisioning,
  `--apply-peaks` trusts only PASSED >=2 s runs, debt-line reasons):
  64 pass, 0 fail. `python3 tools/suite.py --list` exits 0 and
  still shows `formal-x86-endtoend` at 6.10 GB measured ->
  `module` (24 GB, 3.9x) with 0 over-provisioned jobs: no re-class
  made (no MEASURED peak from a PASSED >=2 s run was taken here,
  and a per-proof peak never backs a memclass). A `ps` walk showed
  no `measure_proof_peaks`/`wide_expr` run in flight.
  `python3 tools/dangling_doc_refs.py --ratchet` exits 0 before
  this entry (no new citations).
- NOT DONE (unchanged): the integrator-alone bare-harness run
  `python3 tools/measure_proof_peaks.py wide_expr` (outer wrap
  only at >= 160 minutes if fleet accounting requires one), its
  harness-written record, and the `peak - 6554` MB note. Doc
  stays open.
- CONTROL-STATUS: PARTIAL
