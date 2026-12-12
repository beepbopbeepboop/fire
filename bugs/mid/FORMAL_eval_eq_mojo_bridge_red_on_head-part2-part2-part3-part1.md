# FORMAL: measure the `bigbody_proof` peak and commit its record to `formal/proof_memory_peaks.json`

Part 1 of 2 of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.md`
(the registration of `bigbody_proof` in `PROOF_MEMORY_MB`).

## Goal

`formal/proof_memory_peaks.json` has no `bigbody_proof` entry (it holds
`list_literal_index`, `wide_expr`, `wide_recv` only), so nothing can register a
ceiling for `bigbody_proof` yet. This part produces that record by running the
measurement harness, not by hand.

## Acceptance

- `formal/proof_memory_peaks.json` contains a `bigbody_proof` entry written by
  `tools/measure_proof_peaks.py bigbody_proof` (its `peak_rss_mb` is the peak
  printed by the wrapper, and its `text_sha256` is the current emitter's
  fingerprint for `_generate("bigbody_proof")`).
- The harness's printed `registration:` line for that run is recorded in this
  doc's Status (the decision part 2 will apply), whether it names a
  `PROOF_MEMORY_MB` entry or says the stem stays out.
- `formal/lean.py` is not changed by this part.

## Prerequisite (must land first)

The frame-carry shrink changes the generated `bigbody` text, so a peak measured
before it is stale on arrival. Land these first, in this order:

1. `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2.md`
   (and its sub-parts, `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2-part2.md`
   if present on master);
2. `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3.md`.

Part 1 of the frame-carry split (commit c42edd88e) is already on master.
If either is not landed when you start, STOP and report it; do not measure.

## Steps

1. Confirm the prerequisites on master (`git log --oneline` for the frame-carry
   commits, and `python3 test_formal_lean_proof_memory_ceiling.py
   TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh` should
   then fail only with "no bigbody_proof record", not with a stale fingerprint).
2. Run the measurement ALONE, under the memory wrapper, with nothing else in
   flight on the lane:

       python3 tools/memslot.py --gb 8 --label bigbody-measure -- python3 tools/measure_proof_peaks.py bigbody_proof

   A wall-clock kill records nothing: re-run. A memcap MEMORY breach IS a
   measurement and records its peak.
3. Record the printed `registration:` line in this doc's Status. Do not
   hand-edit a peak the wrapper did not print.
4. Commit `formal/proof_memory_peaks.json` (and this doc's Status) together.

This is one heavy Lean run (`MEASURE_WALL_S` 9000). It is the designated heavy
step of the parent doc. A light worker runs it only when the controller or the
integrator assigns it; otherwise report `CONTROL-STATUS: PARTIAL` with this step
under NOT DONE.

## Done when

    python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh

Pure Python, under a second (it reads the JSON and the emitter's text
fingerprint; it runs no Lean). Red today with "no bigbody_proof record"; green
once step 4 is committed with a fresh fingerprint.

## Notes

- Round 13 measured the walked `bigbody` at 6.1 GB, before the frame-carry
  shrink. Only the peak measured here counts.
- This part does not claim `bigbody` passes, and does not change the policy in
  `formal/lean.py`. Part 2 applies the registration.
- Relevant tests: `test_bigbody_freshness_accepts_a_record_of_the_current_text`
  (must stay green) and `test_table_matches_the_measured_peaks` (starts checking
  this record as soon as it lands, so it must be committed with its registration
  or with the stays-out outcome).

## Status

Filed 2026-12-11 by the replan of
`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.md`.
Not started. Nothing landed in this part yet.
