SPLIT: FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2-part1, FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2-part2, FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2-part3
# FORMAL: register `bigbody_proof` in `PROOF_MEMORY_MB` from its measured record

Part 2 of 2 of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.md`
(the registration of `bigbody_proof`). Depends on
`FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part1` (deleted)
(the `bigbody_proof` record must exist in `formal/proof_memory_peaks.json`).

## Goal

`formal.lean.PROOF_MEMORY_MB` carries the `bigbody_proof` entry the policy
computes from its measured peak, so `proof_memory_mb("bigbody_proof.lean")`
returns the policy ceiling and not the corpus default 6144. Today a ceiling
firing there is misread as "the checker ran out", not a verdict.

## Acceptance

- If `proof_ceiling_mb(peak)` is not `None`: `PROOF_MEMORY_MB["bigbody_proof"]`
  equals it, and `proof_memory_mb("bigbody_proof.lean")` returns the same value.
- If it IS `None` (the needed ceiling exceeds `CEILING_MAX_MB` 8192): the stem
  stays out of `PROOF_MEMORY_MB`, `proof_memory_mb("bigbody_proof.lean")` returns
  `LEAN_MEMORY_MB`, and this doc's Status records the outcome with the peak.
- The decision matches the `registration:` line printed by
  `tools/measure_proof_peaks.py` for the record. Do not choose a value by hand.
- The policy in `formal/lean.py` (`proof_ceiling_mb`, `CEILING_MARGIN`,
  `CEILING_MAX_MB`, `ceil_to_512`) is not changed.

## Steps

1. Read the `bigbody_proof` entry in `formal/proof_memory_peaks.json` and its
   `peak_rss_mb`.
2. Compute the outcome with `proof_ceiling_mb(peak)` (or read the
   `registration:` line recorded in part 1's Status).
3. If the outcome is an entry, add `"bigbody_proof": <ceiling>` to
   `PROOF_MEMORY_MB` in `formal/lean.py`, in the same place the other stems sit.
   If it is `None`, change nothing in `formal/lean.py` and record the peak in
   this doc's Status.
4. Run the Done-when test and the boundary test (both must pass).
5. Commit. Then delete the parent and its part docs, because the work is done:
   `git rm bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.md`,
   the part-1 doc `FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part1`
   (already deleted), and this doc. Then run `python3 tools/dangling_doc_refs.py --ratchet` and fix
   any citation it names (rewrite it to name the bug, or delete the sentence).
   Include the deletions and the ratchet fixes in the same commit.

## Done when

    python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_ceiling_matches_policy

Pure Python, under a second, no Lean. Red today on the missing record; green
once part 1 has committed the record and step 3 is applied. The boundary test
`TestMemoryCeilingTableMatchesRecord.test_bigbody_registration_boundary` must
also stay green.

## Notes

- This part does not claim `bigbody` passes. It fixes the ceiling
  configuration only.
- `test_table_matches_the_measured_peaks` checks every record against the
  table, so the entry and the record must land in the same commit.
- `test_wide_expr_record_is_fresh` is red on master for a reason unrelated to
  this part (the `wide_expr` record predates `text_sha256`); it belongs to
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.md`, not here.

## Status

Filed 2026-12-11 by the replan of
`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.md`.
Not started. Blocked on part 1 (the `bigbody_proof` record).

### 2026-12-11 (lane bug-formal-eval-eq-mojo-bridge-red-on-he-7): verified blocked, next steps pinned

Measured on this branch's base `4e87cbb1c`:

- `formal/proof_memory_peaks.json` holds only `list_literal_index`,
  `wide_expr`, `wide_recv` — no `bigbody_proof` record. `formal/lean.py`'s
  `PROOF_MEMORY_MB` holds only `wide_recv: 8192` and
  `list_literal_index: 6656`, so `proof_memory_mb("bigbody_proof.lean")`
  resolves to the corpus default 6144. Nothing is registerable yet, and no
  value may be chosen by hand (Acceptance above).
- Done when, red for exactly the documented reason:
  `python3 tools/memslot.py --gb 8 --label bigbody-ceiling-donewhen -- python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_ceiling_matches_policy`
  fails with "'bigbody_proof' not found in {list_literal_index, wide_expr,
  wide_recv}". The boundary and table tests stay green (3 tests OK under
  memslot): `proof_ceiling_mb(6554) == 8192`, `proof_ceiling_mb(6555)` is
  `None`, and the current table matches the current three records.
- Current generated `bigbody_proof` text (generation only, memslot 8 GB,
  0.2 GB peak, no Lean): 1 149 819 bytes / 15 108 lines,
  `text_sha256 7c102985e19ad1bebdcf114584198a6e30a1f17b56c615a4845cd29df8a05bcd`.
  Snapshot only: the fingerprint at measurement time is the one that counts,
  and it will move again when the remaining frame-carry parts land.
- Part 1's prerequisites are NOT landed, verified in code, not just in docs:
  1. `FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2-part2` (deleted)
     (the ret block's `hfr_{R_bi}` cites `{S}_ret_frame`): the lemma is
     declared (`formal/arm64_proof_gen.py` near L8613) but `_ret_and_terminal`
     (near L16642) still proves `hfr_{R_bi}` with the inline
     `simp (disch := omega) [UInt64.toNat_sub, ...]` and does not cite it.
  2. `FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3` (deleted)
     (the arm frame carries): the doc was claimed by another worker at
     measurement time (`bug-mid-formal-eval-eq-mojo-bridge-red-o-3`,
     2026-12-11) and has since landed (deleted) — outside this lane's claim;
     not touched from here.
  Part 1's own doc states the rule: if either prerequisite is not landed,
  STOP and do not measure. A peak measured now would carry a fingerprint the
  remaining emitter changes invalidate on arrival.
- This lane therefore ran no measurement and changed no code or policy: the
  measurement is the one heavy Lean run (`MEASURE_WALL_S` 9000) that part 1
  reserves for the integrator / a heavy lane.

Exact next steps (in order, for the integrator or a heavy lane):

1. Land the two prerequisites above (each deletes its own doc and runs the
   ratchet per its Steps).
2. Run the measurement ALONE, then apply its printed decision in the SAME
   commit as the record (so `test_table_matches_the_measured_peaks` never
   sees a record without its registration):
   `python3 tools/memslot.py --gb 8 --label bigbody-measure -- python3 tools/measure_proof_peaks.py bigbody_proof`.
   Record the harness's `registration:` line in part 1's Status. If it names
   an entry, add `"bigbody_proof": <ceiling>` to `PROOF_MEMORY_MB` in
   `formal/lean.py` beside the existing stems (policy constants unchanged).
   If it says the stem stays out, change nothing in `formal/lean.py` and
   record the peak and outcome here instead.
3. Run the Done when test and the boundary test (both must pass), plus
   `TestMemoryCeilingTableMatchesRecord.test_table_matches_the_measured_peaks`.
4. Delete the parent
   `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.md`,
   part 1 `FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part1` (deleted),
   and this doc in that commit; run
   `python3 tools/dangling_doc_refs.py --ratchet` and fix every citation it
   names, in the same commit.
