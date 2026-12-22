# FORMAL x86 endtoend memory ceiling: re-measure list_literal_index and enter it in PROOF_MEMORY_MB if it fits

Part 2 of bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4.md (see its SPLIT line).
Independent of part 1 (the other stem).

## Goal

Re-measure the real Lean peak of the `list_literal_index` stem after the parent
doc's cost reductions (parts 1-3 of FORMAL_x86_endtoend_memory_ceiling_over8GB
have landed), and either enter it in the per-proof ceiling table or record the
gap.

Last measured 2026-11-24: peak 6963 MB, returncode 1, wall 1587 s, recorded in
`formal/proof_memory_peaks.json`. That record predates the cost reductions, so
it is stale.

Fits iff `formal.lean.proof_ceiling_mb(peak)` is not `None`, i.e. peak <= 6554 MB.
At 6963 MB it does not fit today, so the cost reduction must bring the peak down
by at least 6% (6963 -> 6554) for the stem to enter the table.

## Acceptance

- `formal/proof_memory_peaks.json` has a fresh `list_literal_index` record from
  this measurement: `peak_rss_mb`, `returncode`, `wall_s`, `ran_at` updated,
  produced by `python3 tools/measure_proof_peaks.py list_literal_index` (the
  harness wraps `lean` in `tools/memslot.py --gb 8`).
- If `proof_ceiling_mb(peak)` is not `None`: `PROOF_MEMORY_MB["list_literal_index"]`
  in `formal/lean.py` equals that ceiling, and if the corpus run now elaborates
  to `PROVED` (or `PROVED` with a counted hole), the `formal-x86-endtoend`
  `expect=` count in `tools/suite.py` is updated in the same commit.
- If the peak is above 6554 MB: `list_literal_index` stays absent from
  `PROOF_MEMORY_MB`, and this doc's Status records the measured peak and the
  remaining gap (`peak - 6554` MB, and the % reduction still needed). Do NOT
  raise `CEILING_MAX_MB`.
- The measurement is a heavy step (about 26 minutes wall, 8 GB). It must run
  alone, under the memslot wrapper, not in a parallel batch with the other stem.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py` (pure Python, no Lean run).
Command: `python3 test_formal_lean_proof_memory_ceiling.py`

The existing `test_table_matches_the_measured_peaks` already passes on the stale
record, so it does not prove this part. Add one assertion to that file,
`test_list_literal_index_record_is_fresh`: the JSON has a `list_literal_index`
record whose `ran_at` is later than the commit that landed the parent doc's
part 2/3 cost reduction (find it with `git log --oneline -- formal/x86_64_endtoend_test.py`,
and use that commit's author date). The test then passes only after this
measurement is committed.

## Status

- Filed 2026-12-09 by the replan of FORMAL_x86_endtoend_memory_ceiling_over8GB-part4.
  Stale baseline: peak 6963 MB (2026-11-24), needs a >= 6% cut to fit.
- 2026-12-10, LAND decision for branch `work/bug-land-formal-x86-endtoend-memory-ceil-7`
  (DROP, nothing from it lands). The branch (archived at
  `refs/archive/work/bug-land-formal-x86-endtoend-memory-ceil-7`, tip `e6e1c5dee`)
  holds a fresh `list_literal_index` record: peak 4915 MB, returncode 1, wall 4683.7 s,
  `ran_at` 2026-12-10T07:14:18Z. That number is NOT a cost. Lean refused the proof
  partway through (`Expected type must not contain free variables`, line 2879), so the
  peak is how far it got. See the free-variables bug it named (fixed
  2026-12-10 by the `hcnt{k}` shift-count fix, commit 28050468c; its doc
  was deleted with the fix).
  Not landed, for three reasons:
  - Its `PROOF_MEMORY_MB["list_literal_index"] = 6144` entry would bless the refused
    peak, which the free-variables doc says must not be entered.
  - Its freshness test `test_list_literal_index_record_is_fresh` fails on master (the
    master record's `ran_at` 2026-11-24 predates the 2026-12-09 cost reduction). Landing
    the new record makes it pass, but only by making 4915 MB "fit" the table.
  - `test_table_matches_the_measured_peaks` requires a table entry for any stem whose
    record fits, so the record cannot land without either that entry or a rule that
    keeps elaboration refusals out of the fit check. Choosing between those is a
    decision for after the free-variables bug is fixed.
  Master already carries the branch's `measure_proof_peaks.py` fixes (`MEASURE_MINUTES`,
  `measured_peak_mb`, `rejection_summary`), so the only new content was the record,
  the table entry, the test and an `expect=` text update.
  Next step: fix `FORMAL_x86_endtoend_list_literal_index_free_variables`. Once the
  generated proof elaborates, re-run `python3 tools/measure_proof_peaks.py list_literal_index`
  alone under the memslot wrapper. Then take the freshness test from the archived ref,
  and enter the stem in `PROOF_MEMORY_MB` only if `proof_ceiling_mb(peak)` is not `None`.
- 2026-12-11, part-2 round: the free-variables fix landed (28050468c) and its
  doc was deleted with it; the fresh whole-file measurement is now landed in
  the tree (refused -- heartbeat timeout at step 89 of 98, peak 4813 MB,
  ran_at 2026-12-11T21:00:38Z,
  `bugs/x86/FORMAL_x86_endtoend_list_literal_index_heartbeat_timeout.md`), and the
  part-2 decision removed the refused-peak entry from `PROOF_MEMORY_MB`: a
  refused record cannot back a ceiling regardless of whether its peak "fits",
  so the stem's resolver value is now `LEAN_MEMORY_MB`. The 2026-12-10
  entry's next step still stands, with the blocker renamed: the generated
  proof does not elaborate yet (heartbeat timeout), and when it does,
  re-measure and enter the stem only if the record shows `returncode` 0 AND
  `proof_ceiling_mb(peak)` is not `None`.

- 2026-12-19, Linux ELF host: the heartbeat blocker is fixed in the emitter
  by the chain-priced `maxHeartbeats` (`_HEARTBEAT_LIMIT` 20000000 *
  (`ceil(emitted steps / 16)` + 2); 98 steps -> 180000000) and the ELF
  GOT-call leaf arms; see
  `bugs/x86/FORMAL_x86_endtoend_list_literal_index_heartbeat_timeout.md`
  Status for the tests and the fresh text sha256 `34ab8aa7...5042c12`
  (306165 chars, budget 180000000).  The stem's Done-when is still the
  alone harness run: `python3 tools/measure_proof_peaks.py
  list_literal_index` must record `returncode` 0 and its derived ceiling
  (if not `None`) is what may enter `PROOF_MEMORY_MB`.  No record, table
  entry or marker changed; doc stays open.

- 2026-12-20, Linux ELF host: the sibling post-heartbeat `wide_recv`
  harness run was stopped at the default wall limit after 8940.8 s
  (rc 124, RSS ~5.7 GiB, no record written) with no heartbeat or memory
  refusal.  The harness now accepts `--wall-minutes <driver budget>`
  (`tools/measure_proof_peaks.py`; inner memcap one minute less; default
  150 unchanged), pinned by `test_measure_proof_peaks.py` (31 OK).
  `list_literal_index`'s alone record is still owed and must use a
  wall budget above the default; no record, entry, table or
  marker changed and the doc stays open.
