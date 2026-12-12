# FORMAL: register `bigbody_proof` in `PROOF_MEMORY_MB` from its measured record

Part 2 of 2 of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.md`
(the registration of `bigbody_proof`). Depends on
`bugs/mid/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part1.md`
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
   `git rm bugs/mid/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part1.md`,
   and this doc. Then run `python3 tools/dangling_doc_refs.py --ratchet` and fix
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
