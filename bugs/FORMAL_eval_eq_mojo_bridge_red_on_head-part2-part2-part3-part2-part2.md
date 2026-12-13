# FORMAL: verify `bigbody_proof` registration boundary logic

Part 2 of 3 of the replan of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2.md`.
Independent of the measurement; pure policy logic test.

## Goal

Ensure the `proof_ceiling_mb` policy boundary for `bigbody_proof` is correctly
implemented: at 6554 MB the policy yields 8192 (entry required), at 6555 MB the
1.25 margin pushes the needed ceiling past `CEILING_MAX_MB` 8192 (stem must stay
out). This test pins the threshold so a change to `CEILING_MARGIN` or the
rounding moves it without touching the measurement.

## Acceptance

- `proof_ceiling_mb(6554) == 8192`
- `proof_ceiling_mb(6555) is None`
- `proof_ceiling_mb(8192) is None` (an 8 GB memcap breach records 8192 MB,
  already past the fit line)

## Steps

No code changes needed. The boundary test already exists in
`test_formal_lean_proof_memory_ceiling.py` as
`TestMemoryCeilingTableMatchesRecord.test_bigbody_registration_boundary`.
Verify it passes.

## Done when

    python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_registration_boundary

Pure Python, under a second, no Lean. Green on master and must stay green.

## Status

Filed 2026-12-12 by the replan of
`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2.md`.
Ready to verify.