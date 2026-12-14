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
     memory by `bugs/mid/FORMAL_x86_endtoend_list_literal_index_heartbeat_timeout.md`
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
