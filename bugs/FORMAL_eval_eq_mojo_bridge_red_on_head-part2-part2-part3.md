# FORMAL: register `bigbody_proof` in `PROOF_MEMORY_MB` per the ceiling policy (part 2-part2 of 3, registration)

Part of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2.md`.
Depends on `bugs/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2.md`
(the `bigbody_proof` record must exist).

## Goal

Make `formal.lean.PROOF_MEMORY_MB` carry the `bigbody_proof` entry the policy
computes from its measured peak, so `proof_memory_mb("bigbody_proof.lean")`
returns the policy ceiling and not the corpus default 6144. Today
`proof_memory_mb("bigbody_proof.lean")` silently resolves to 6144, and round 13
showed that a ceiling firing there is classified as "the checker ran out", not a
verdict.

## Acceptance

- If `proof_ceiling_mb(peak)` is not `None`: `PROOF_MEMORY_MB["bigbody_proof"]`
  equals it.
- If it IS `None` (the needed ceiling exceeds `CEILING_MAX_MB` 8192): the stem
  stays out of the table, and the doc's Status records that outcome with the
  peak, mirroring the existing over-ceiling stems.
- `proof_memory_mb("bigbody_proof.lean")` returns the same value the table
  holds (or `LEAN_MEMORY_MB` when absent by policy).
- The policy in `formal/lean.py` is not changed here.

## Done when

New method `TestMemoryCeilingTableMatchesRecord.test_bigbody_ceiling_matches_policy`
in `test_formal_lean_proof_memory_ceiling.py` (added in this part). It reads the
`bigbody_proof` record and asserts the table entry (or policy-mandated absence)
against `proof_ceiling_mb(peak)`, and that the resolver agrees. Run:

    python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_ceiling_matches_policy

Pure Python, no Lean; seconds. Red until part 2 lands the record; then green.

## Notes

- Round 13 measured the walked `bigbody` at 6.1 GB peak. That number predates
  the frame-carry shrink, so the measured peak in part 2 is what counts, not
  this note.
- This part fixes ceiling configuration only. It does not claim `bigbody` passes.
