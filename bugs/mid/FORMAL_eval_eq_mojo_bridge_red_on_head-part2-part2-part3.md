# FORMAL: register `bigbody_proof` in `PROOF_MEMORY_MB` per the ceiling policy (part 2-part2 of 3, registration)

Part of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2.md`.
Depends on `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2.md`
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

## Status (2026-12-10)

PARTIAL. Landed: the red regression test
`TestMemoryCeilingTableMatchesRecord.test_bigbody_ceiling_matches_policy` in
`test_formal_lean_proof_memory_ceiling.py`. It fails with the intended message:
`formal/proof_memory_peaks.json` has no `bigbody_proof` record. It goes green
only once the record exists and `PROOF_MEMORY_MB` (or the absence) matches
`proof_ceiling_mb(peak)`.

Not done, blocked on upstream parts:

1. The bridge-lane peak harness (`bigbody_proof` through `formal/bridge_proof.py`,
   `BRIDGE_STEMS` in `tools/measure_proof_peaks.py`) has landed in commit
   `c7cb3e0c5`; its doc was deleted with that fix. Nothing is left in this step.
2. The frame-carry shrink (the nested-walk per-block frame carries, planned in
   commits `75c712b77`..`438e439fa`) has not landed; it has no doc at a `bugs/`
   path now.
3. `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2.md` has not
   landed: no `bigbody_proof` record. Its measurement is one heavy Lean run
   (`python3 tools/measure_proof_peaks.py bigbody_proof`) for the integrator,
   not a light worker.

Next step once those land: the measured record drives the `PROOF_MEMORY_MB`
entry, and this test goes green. Do not hand-edit `PROOF_MEMORY_MB` without the
record.

Pre-existing, unrelated to this part: `test_wide_expr_record_is_fresh` is red on
this tree (the `wide_expr` record's `text_sha256` does not match the current
emitter). Its fix is a re-measurement of `wide_expr`, not this change.
