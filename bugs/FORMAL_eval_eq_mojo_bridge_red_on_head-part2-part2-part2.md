# FORMAL: record the `bigbody_proof` peak with its text fingerprint (part 2-part2 of 3, measurement)

Part of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2.md`.
Depends on the harness being able to generate `bigbody_proof` through the bridge
lane (landed: `tools/measure_proof_peaks.py` routes it through
`formal/bridge_proof.py::generate_proof`) AND on the sibling
`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1.md` (the frame-carry
shrink changes the generated text; a peak measured before it is stale).
Part 3 depends on this part.

## Goal

Measure `bigbody_proof` once, on the post-shrink text, and commit the record to
`formal/proof_memory_peaks.json`: `peak_rss_mb` from the memslot/memcap peak
line, `mem_limit_mb` 8192, `text_sha256` of the exact text Lean read, and the
usual fields.

## Acceptance

- `formal/proof_memory_peaks.json` gains a `bigbody_proof` record with every
  field `validate_record` requires (`stem`, `returncode`, `peak_rss_mb`,
  `wall_s`, `lean_version`, `mem_limit_mb`, `ran_at`, `text_sha256`).
- The record's `text_sha256` equals the sha256 the current emitter produces,
  so a later emitter change makes it visibly stale.
- The peak is taken only from the wrapper's printed peak line. A run killed on
  the wall limit, or one with no peak line, records NOTHING.
- Whether `bigbody` then passes Lean with 0 sorries is NOT claimed here; that
  is the integrator's `formal_sweep` verdict.

## Done when

New method `TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh`
in `test_formal_lean_proof_memory_ceiling.py` (added in this part), mirroring
`test_wide_expr_record_is_fresh`: the `bigbody_proof` record exists and its
`text_sha256` equals the current emitter's text fingerprint. Run:

    python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh

Pure Python, no Lean process; seconds. Red until the record is committed.

## Measurement

    python3 tools/measure_proof_peaks.py bigbody_proof

This is ONE heavy Lean run under `memslot --gb 8` (the sibling stems took
26 to 37 minutes each; `bigbody` is larger). It is a heavy job: a light worker
must NOT run it. If the controller has not allowed a heavy run, finish
`CONTROL-STATUS: PARTIAL` with `python3 tools/measure_proof_peaks.py bigbody_proof`
named under NOT DONE for the integrator. If the 8 GB memslot kills the run
before a peak line prints, record nothing and say so.

## Notes

- Run the measurement alone, after part 2-part2-part1 and the sibling
  part2-part1 have landed, so the fingerprint matches the text measured.
