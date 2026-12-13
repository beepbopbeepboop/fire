# FORMAL: register `bigbody_proof` ceiling in `PROOF_MEMORY_MB`

Part 1 of 3 of the replan of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2.md`.
Depends on the `bigbody_proof` record existing in `formal/proof_memory_peaks.json`
(measured by the integrator/heavy lane via `tools/measure_proof_peaks.py bigbody_proof`).

## Goal

Add the computed ceiling for `bigbody_proof` to `PROOF_MEMORY_MB` in `formal/lean.py`
based on the measured `peak_rss_mb` in `formal/proof_memory_peaks.json`, using the
policy in `proof_ceiling_mb` (peak × `CEILING_MARGIN`, `ceil_to_512`, floored at
`LEAN_MEMORY_MB`, never above `CEILING_MAX_MB`).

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
   `registration:` line recorded by the measurement run).
3. If the outcome is an entry, add `"bigbody_proof": <ceiling>` to
   `PROOF_MEMORY_MB` in `formal/lean.py`, in the same place the other stems sit
   (beside `wide_recv`). If it is `None`, change nothing in `formal/lean.py` and
   record the peak and outcome in this doc's Status.
4. Commit the change.

## Done when

    python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_ceiling_matches_policy

Pure Python, under a second, no Lean. Requires the `bigbody_proof` record to
exist in `formal/proof_memory_peaks.json` (measured separately by the
integrator/heavy lane). Red today on the missing record; green once the record
is committed and this part's step 3 is applied.

## Status

Filed 2026-12-12 by the replan of
`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2.md`.
Blocked on the `bigbody_proof` record being measured and committed (integrator
task).