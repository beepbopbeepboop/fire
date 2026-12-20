SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4 (part1 landed: the generated-text cost baseline is pinned by test_formal_x86_endtoend_hval_cost_baseline.py; part2 landed: each distinct peel triple is named once, pinned by test_formal_x86_endtoend_peel_named_once.py; part3 landed: one named memory-invariance fact per register-only form, pinned by test_formal_x86_endtoend_hmem_named_once.py)

SPLIT: FORMAL_x86_endtoend_memory_ceiling-part3 (landed the per-proof ceiling mechanism and wide_recv's entry; this doc covers the two stems whose ceiling exceeds 8192 MB).

# FORMAL_x86_endtoend_memory_ceiling: two proofs still exceed the 8192 MB ceiling

## Symptom, measured

    python3 tools/measure_proof_peaks.py  (measured 2026-11-24)

    wide_expr           peak 7987 MB -> needs 10240 MB ceiling (exceeds 8192)
    list_literal_index  peak 6963 MB -> needs 8704 MB ceiling (exceeds 8192)

Both stems were measured under `-M 8192` with the memory ceiling harness.
The per-proof ceiling mechanism (part 3 of FORMAL_x86_endtoend_memory_ceiling)
can only raise a proof's `-M` up to `CEILING_MAX_MB = 8192` (the machine's
memslot reservation). These two proofs need more than 8192 MB, so they stay
out of `PROOF_MEMORY_MB` and still fail under the corpus default of 6144 MB.

`wide_recv` fit under 8192 MB (peak 6349 MB -> ceil_to_512 = 8192 MB) and is
now in the table. This doc covers the two that do not fit.

## Why the memory is needed

`list_literal_index` has a 47-successor, 26-lemma scale (the coverage run's
report). Its per-step `hval` chain exists because one `simp` over the whole
chain did not finish in 1500 s on `wide_recv` (`emit_value_facts`'s docstring
records the measurement). The cost moved from wall-time to memory, and these
two files are where the memory form bites.

`wide_expr` was measured at 7987 MB -- just under the 8192 MB ceiling, but its
rule-based ceiling (ceil_to_512 of peak x 1.25) would be 10240 MB, which
exceeds the machine's reservation limit.

## Next step

1. Reduce the per-step `hval` chain cost: the simp set re-normalizes the nested
   `mem_write_bytes` `ite` at every step on the long paths. The addresses they
   peel should be reduced once and named, so the per-step facts are cheaper.
   This is the `hval` chain cost reduction from the original bug's step 2.
2. After the cost drops, re-measure each stem's peak. When a stem's measured
   peak fits under 8192 MB with the 1.25 margin, it can be added to
   `PROOF_MEMORY_MB` (see part 3 of the bug).

## Done when

`wide_expr` and `list_literal_index` elaborate to completion (`PROVED`, or
`PROVED` with a counted hole named), and no generated proof in the corpus is
rejected by the `-M` ceiling.

## Status

- 2026-12-13, branch `work/a20n203-formal-x86-endtoend-memory-cei`
  (base `5e6656773`): planning-grade reconciliation plus two landed
  preflight pins. No heavy Lean run was started this round; the sole
  remainder is the integrator's alone measurements below. The Symptom
  figures above (7987 / 6963 MB, 2026-11-24) predate every cost
  reduction and decide nothing now.
- Ancestor check against this base (prior rounds' pins): LANDED here --
  part 1 baseline (`2cd541c05`), peel-named-once (`f94f2279a`,
  `c8dc72f59`), hmem-named-once (`0208a889b`), per-proof ceiling
  mechanism + `wide_recv` entry (`467c5bbba`), `CHAIN_BLOCK` split and
  shared-simp hoist for `wide_expr` (`e9c9f0b47`; cost pins corrected
  in `ffa40e5fb` and the tree's `PINNED` already reads the measured
  408831 chars / 194), cost-baseline registration (`b9bd9d3c7`).
  NOT ancestors, dispositions: `32f33a43c` / `46b1db534`
  (`list_literal_index` entered at 6144 MB from a refused record) are
  SUPERSEDED -- the tree carries the later refused-record decision
  (entry dropped; see the `PROOF_MEMORY_MB` comment in `formal/lean.py`
  and `test_refused_record_keeps_list_literal_index_out_of_the_table`),
  so do not land them. `ed7ef41d2`'s pin restore is already in this
  tree; its schema-pin half lands this round (below).
  `2db8e8b45` (an earlier root-pin draft on an unlanded branch) is
  adapted and landed this round rather than cherry-picked, because
  the ceiling file has since gained the bigbody stem.
- Landed this round, in `test_formal_lean_proof_memory_ceiling.py`:
  - `_over8gb_root_blocker` + `test_over8gb_root_both_stems_elaborate_and_fit`:
    the root's own conjunction over BOTH stems. Refused blocks
    whatever its peak; clean over the 6554 MB fit line blocks with the
    gap named; clean fitting needs `PROOF_MEMORY_MB[stem]` at exactly
    `proof_ceiling_mb(peak)`. RED by design today at exactly the two
    pre-existing freshness gates (one subtest per stem).
  - `test_over8gb_root_blocker_distinguishes_outcomes`: green
    synthetic pins for refused / clean-fitting / clean-over-fit.
  - Schema preflight in `test_wide_expr_record_is_fresh` (mirroring
    `test_bigbody_record_is_fresh`): the committed `wide_expr` record
    must also pass `validate_record` under the fixed `-M 8192`, with an
    aware-UTC `ran_at`, so a hand-written fingerprinted record with an
    invented peak cannot turn the Done-when green.
- Current text (probed text-only via the harness's `_generate`, twice,
  identical; no Lean): `wide_expr` 408831 chars, sha256
  `7e9f240c...427241`, 1736 `all_goals sorry`;
  `list_literal_index` 308162 chars, sha256 `eaf44d64...319e4`,
  928 `all_goals sorry`. Committed records are both stale:
  `wide_expr` peak 7987 MB, rc 1, 2026-12-10, NO `text_sha256`
  (pre-split, pre-hoist); `list_literal_index` peak 4813 MB, rc 1,
  2026-12-11, sha256 `410241d0...` (heartbeat timeout at step 89 of
  98), fingerprint no longer matches the current emitter.
- Exact integrator sequence to close this root (alone on the box,
  never both stems in one batch):
  1. `wide_expr`: `python3 tools/memslot.py --gb 8 --minutes 160
     --label wide-expr-split -- python3 tools/measure_proof_peaks.py
     wide_expr` (the harness itself wraps `lean` at `--minutes 149`
     under `-M 8192`; ~2 h). Commit ONLY the resulting
     `formal/proof_memory_peaks.json` record -- never hand-written,
     never re-classed without that measured peak -- then take exactly
     one branch: FIT (fresh + rc 0 + `proof_ceiling_mb(peak)` not
     None -> entry at that ceiling in `formal/lean.py`; no
     `CEILING_MAX_MB` raise); GAP (fresh + rc 0 + ceiling None ->
     stays absent, record `peak - 6554` MB in both Status sections,
     next reduction is the filed `CHAIN_BLOCK` 16 -> smaller part in
     `…-part4-part1-part3`, one variable at a time, then re-measure
     alone); REFUSED (fresh + rc != 0 -> no entry whatever the peak).
  2. `list_literal_index`: its elaboration is blocked upstream of
     memory by `bugs/x86/FORMAL_x86_endtoend_list_literal_index_heartbeat_timeout.md`
     (cumulative `maxHeartbeats` at step 89 of 98). Run that doc's
     experiment/fix first, then its alone re-measurement
     (`--minutes` sized to the harness's own bound, gb 8); only a
     fresh rc 0 record re-opens the entry decision (entry iff
     `proof_ceiling_mb(peak)` is not None; the refused-record pin is
     reworked in that commit).
  3. Rerun `test_over8gb_root_both_stems_elaborate_and_fit` -- green
     only when both stems are fresh, elaborated and fitting. Only
     then delete this doc in the same commit, run
     `tools/dangling_doc_refs.py --ratchet`, and regenerate the
     formal/bug indices if they cite it. Suite memclasses move only
     via `--apply-peaks` from PASSED >= 2 s runs (`tools/suite.py`);
     no memclass is re-classed from a refused or partial peak.
- Verification this round (all under `tools/memslot.py --gb 8`):
  ceiling file 21 tests / 5 failing methods -- the 4 pre-existing
  freshness reds (`wide_expr` x2, `list_literal_index` freshness,
  `bigbody_proof` freshness, the last another stem's) plus the new
  root red at the same two freshness gates; synthetic blocker test
  green. `test_formal_x86_endtoend_hval_cost_baseline` (2),
  `…_peel_named_once` (4), `…_hmem_named_once` (6) and
  `test_measure_proof_peaks` (26) all OK. `test_suite.py`: 578 passed,
  7 failed, every memclass/ratchet/`--apply-peaks` check PASS; the 7
  failures are pre-existing budgets/disabled/estate/dangling items in
  other files. No emitter, `formal/lean.py`, peaks-record or
  `tools/suite.py` change; no memclass re-classed. The doc stays open.
- 2026-12-14, branch `work/a20n258-formal-x86-endtoend-memory-cei`
  (base `bc0cf6c9b`; master at check `219e404a4`, 7 commits ahead
  here, this doc unchanged `HEAD..master`): planning round,
  `CONTROL-STATUS: PARTIAL`. No code, record, table or marker change;
  no Lean measurement started (integrator-alone runs are not this
  lane's, and the box was not alone: load ~10-18 at check, the text
  probe below queued behind other reservations). Only-new facts;
  the a20n203 entry above stands except where this one supersedes
  its launch wording.
- Ancestor check this round (`git merge-base --is-ancestor` vs both
  HEAD and master): prerequisite (a) a20n226 `entry_ceiling_mb`
  (`b6c731d79`/`c0420eb41`) landed on both; prerequisite (b)
  a20n228 corpus per-stem ceiling (`0caa3bc10`/`4d524a8d6`) landed
  on both; a20n229 (`af8386b3a`, part4 planning with the corrected
  harness-direct sequence) on both; a20n247 (`d4b9c71d3`/`bb90022d5`)
  on both; the a20n203 pins re-checked (`2cd541c05`, `f94f2279a`,
  `c8dc72f59`, `0208a889b`, `467c5bbba`, `e9c9f0b47`, `ffa40e5fb`,
  `b9bd9d3c7`, plus land `7af3f6cf1`) still ancestors of both.
  LAND part 2 a20n252 (`e4fa19845`/`70947a9e4`): ancestor of both,
  part-2 doc deleted, suite cost-baseline row the measured 0.2 GB.
  LAND part 1 a20n255 (`fe31d846e`/`3379433a3`): ancestor of master
  only, NOT of this branch's HEAD -- dead `_step_simp` machinery
  removed on master, part-1 doc deleted there, and that commit
  records the emitted text byte-identical before/after
  (`wide_expr` `7e9f240c...427241` / 408831 chars,
  `list_literal_index` `eaf44d64...319e4` / 308162 chars, `cmp`
  clean); a20n256 (`78e01ade1`/`219e404a4`) likewise master-only
  (the LAND part-3 doc's round-2 refresh, not this root doc).
  NOT ancestors of either: the heartbeat lane `87a3cff1a`
  (next bullet) and the prior-round drafts already dispositioned
  above (`32f33a43c`, `46b1db534`, `2db8e8b45` re-checked false
  on both). Launch contract `ed11d93bb` is an ancestor of both:
  the harness books its own reservation, so a bare invocation is
  correct (inner `memslot --gb 8 --minutes 149` around `lean`
  at `-M 8192`, wall budget 9000 s).
- `list_literal_index` is still blocked upstream, now by an
  unlanded lane rather than an unmade decision: `87a3cff1a`
  (branch `work/a20au-formal-x86-endtoend-li` only) adds a scoped
  per-stem heartbeat budget (this stem 80000000, every other stem
  byte-identical per that commit). Its prescribed experiment --
  the raised-budget text run alone under `--gb 8` -- hit the
  wrapper wall timeout under load (no heartbeat or memory error
  printed, peak-before-kill 3.9 GB): inconclusive, not a refusal.
  So that lane's landing and its own alone returncode-0 record
  still precede any list measurement here; if its alone run
  refuses or times out again, raise-vs-split reopens in
  `bugs/x86/FORMAL_x86_endtoend_list_literal_index_heartbeat_timeout.md`.
  `wide_expr` text is unaffected by that lane, so its measurement
  does not wait for it.
- Text probe on this HEAD, twice via the harness `_generate`,
  identical and unchanged from a20n203 (no Lean): `wide_expr`
  408831 chars, sha256 `7e9f240c...427241`, 1736 `all_goals sorry`;
  `list_literal_index` 308162 chars, sha256 `eaf44d64...319e4`,
  928 `all_goals sorry`. Committed records unchanged and still
  deciding nothing: `wide_expr` 7987 MB rc 1, no `text_sha256`
  (2026-12-10, pre-split/pre-hoist); `list_literal_index` 4813 MB
  rc 1 heartbeat step 89/98, sha `410241d0...` (2026-12-11).
  `entry_ceiling_mb` is `None` for both; neither stem is in
  `PROOF_MEMORY_MB` (table: grandfathered `wide_recv` 8192 and
  `bigbody_proof` 8192).
- Verification this round (all under `tools/memslot.py --gb 8`,
  pre-edit tree): ceiling file `test_formal_lean_proof_memory_ceiling.py`
  -- 26 ran, 7 failure entries in 6 methods, every one at a
  freshness gate and none newer in kind than a20n229's census:
  `wide_expr` freshness + policy (missing `text_sha256`),
  `list_literal_index` freshness (`410241d0...` vs current
  `eaf44d64...`), `wide_recv` freshness (sibling), and the root
  conjunction on both stems at those same gates. The one changed
  failure mode is the sibling `bigbody_proof`: its record is now
  elaborated (rc 0, 6246 MB, 2026-12-13, table entry 8192 holds
  and `test_table_matches_the_measured_peaks` passes) but its
  sha `a09ba53a...` no longer matches the current emitter
  (`1734e723...`), so its freshness test stays red on another
  stem's line. Synthetic outcome pins in the same file green:
  root blocker distinguishes refused/fit/gap, refused-record
  backs-no-entry, refused list record keeps the stem out, stem
  resolver is the one lookup. Cost pins green:
  `…_hval_cost_baseline` 2, `…_peel_named_once` 4,
  `…_hmem_named_once` 6, `test_measure_proof_peaks` 28 (the
  a20n203 26 plus a20n226's two refused-verdict pins),
  `test_formal_x86_64_endtoend_memory_ceiling` 13 (a20n228's
  corpus file). `tools/suite.py --list`: `formal-x86-endtoend`
  6.1 GB measured -> `module` 24 GB (3.9x, EXPECTED-FAIL),
  `formal-x86-cost-baseline` 0.2 GB -> `tiny`, 0 over-provisioned
  jobs -- no re-class without a measured peak, none made.
  `test_suite.py`: 569 passed, 10 failed, every
  memclass/ratchet/`--apply-peaks`/recipe-class check PASS; the
  10 failures are pre-existing budgets (3), disabled (2),
  estate, dangling-corpus and formal-doc-index (3) items in
  other files. Ratchet before-capture: exit 1, 39 files over
  baseline, this doc not named.
- Exact integrator sequence (alone, never both stems in one
  batch; supersedes the outer-wrap wording in the a20n203 entry
  above, per `ed11d93bb` and a20n229):
  1. On the then-current master (post-a20n255 tree), freeze the
     emitter and re-confirm both sha256s above; if either differs,
     stop and re-probe -- a record of a different text decides
     nothing. `wide_expr` first, harness-direct bare (it books
     its own 8 GB; do NOT wrap the harness in an outer memslot
     at the default or 150-minute limit -- if fleet accounting
     requires a wrap, >= 160 minutes, per a20n229):
     `python3 tools/measure_proof_peaks.py wide_expr`.
     Commit ONLY the harness-written `formal/proof_memory_peaks.json`
     record -- never hand-written -- then exactly one row via
     `entry_ceiling_mb(rec)`: FIT (rc 0, ceiling not `None` ->
     `PROOF_MEMORY_MB["wide_expr"]` at exactly that ceiling in
     `formal/lean.py`, comment updated, `CEILING_MAX_MB` never
     raised); GAP (rc 0, ceiling `None` -> stays absent, record
     `peak - 6554` MB in both Status sections, next reduction is
     the filed `CHAIN_BLOCK` 16 -> smaller part, one variable at
     a time, then re-measure alone); REFUSED (rc != 0 -> no entry
     whatever the peak, record rc/`error`/peak, quote no gap).
  2. `list_literal_index`: only after `87a3cff1a` (or a split
     successor) has landed and the emitter is final -- the text
     to measure is that lane's final text, not today's
     `eaf44d64...`. Same harness-direct alone run, then the same
     FIT/GAP/REFUSED row; on FIT landing a returncode-0 record,
     rework `test_refused_record_keeps_list_literal_index_out_of_the_table`
     in that commit (it fails by design on a clean record).
     Do not spend an alone run re-measuring today's text: it can
     only re-refuse at the step-89 heartbeat budget.
  3. Rerun `test_over8gb_root_both_stems_elaborate_and_fit` --
     green only when both stems are fresh, elaborated and
     fitting (sibling freshness reds do not block this test).
     Only then delete this doc in the same commit, run
     `tools/dangling_doc_refs.py --ratchet` to zero-new, and
     regenerate the formal/bug indices if they cite it. Any
     `formal-x86-endtoend` expect= change follows a post-entry
     corpus verdict, never arithmetic. Memclasses move only via
     `--apply-peaks` from PASSED >= 2 s runs; never re-class
     from a per-proof or refused peak. The doc stays open.

- 2026-12-19, Linux ELF host: the emitter gained chain-priced
  `maxHeartbeats` (`bugs/x86/
  FORMAL_x86_endtoend_list_literal_index_heartbeat_timeout.md` Status),
  so both stems' texts moved from the 2026-12-14 probes quoted above:
  on this host `wide_expr` is 405806 chars sha256 `54dc9c2d...16081ea`
  (budget 1200000000) and `list_literal_index` 306165 chars sha256
  `34ab8aa7...5042c12` (budget 180000000); the earlier probes
  (408831/308162) were macOS Mach-O emissions, so the cost baseline now
  carries per-host-format image pins.  No record, table entry or marker
  changed: both stems remain absent from `PROOF_MEMORY_MB` and both
  alone measurements remain owed.  The doc stays open.

- 2026-12-20, Linux ELF host: a bare harness run of the post-heartbeat
  sibling `wide_recv` was stopped by the inner memcap wall limit at
  8940.8 s (rc 124, RSS ~5.7 GiB; no record written, no heartbeat or
  memory refusal printed).  The default 9000 s driver budget is not
  established as sufficient for any post-heartbeat stem; run the
  `wide_expr` and `list_literal_index` measurements with an explicit
  budget via the new
  `python3 tools/measure_proof_peaks.py --wall-minutes <minutes>`
  (default 150 unchanged; inner memcap one minute less), pinned by
  `test_measure_proof_peaks.py` (31 tests OK).  Both fresh records,
  entries/verdicts and any marker change remain owed; doc stays open.
