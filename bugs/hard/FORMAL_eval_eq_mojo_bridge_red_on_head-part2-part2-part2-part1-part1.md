# FORMAL: record the `bigbody_proof` peak with its text fingerprint (replan part of 2-2-2-1)

Replan of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2-part1.md`
(that doc is the hard-class original and stays where it is). Its work is the single
remaining measurement of `bigbody_proof` and the record commit. Nothing else in that
chain is light: the frame-carry sibling landed (`aeadcc85d` / `039a09d64`), the sibling
tests and harness refusal rules are in place, and the ceiling registration is a separate
doc (`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.md`).

Filed at easy because the Done-when test is cheap and Lean-free. The measurement step
itself is heavy, so this part can only be finished by the integrator, not by a light
worker.

## Goal

Measure `bigbody_proof` once, on the post-frame-carry text, and commit the record to
`formal/proof_memory_peaks.json`: `peak_rss_mb` from the memslot/memcap peak line,
`mem_limit_mb` 8192, `text_sha256` of the exact text Lean read, and the other fields
`validate_record` requires.

## Acceptance

- `formal/proof_memory_peaks.json` gains a `bigbody_proof` record with every field
  `validate_record` requires: `stem`, `returncode`, `peak_rss_mb`, `wall_s`,
  `lean_version`, `mem_limit_mb`, `ran_at`, `text_sha256`.
- `text_sha256` equals the sha256 the current emitter produces
  (`tools/measure_proof_peaks.py::text_sha256` over `formal/bridge_proof.py::generate_proof`
  output), so a later emitter change makes the record visibly stale.
- The peak comes only from the wrapper's printed peak line. A run ended on the wall
  limit, or one with no peak line, records NOTHING. The harness already refuses both
  (`measured_peak_mb`). Do not hand-write a record.
- Whether `bigbody` passes Lean with 0 sorries is NOT claimed here; that is the
  integrator's `formal_sweep` verdict.

## Done when

`TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh` in
`test_formal_lean_proof_memory_ceiling.py` passes. Today it is red with
"'bigbody_proof' not found in ...". It goes green when the record is committed:

    python3 tools/memslot.py --gb 8 --label bigbody-fresh -- python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh

Pure Python, no Lean process; seconds.

## Measurement (heavy, integrator only)

    python3 tools/measure_proof_peaks.py bigbody_proof

This is ONE heavy Lean elaboration. Its dry run prints the argv under
`memslot --gb 8 --minutes 149`, `lean -j 4 -M 8192 -T 200000`. Sibling stems took 26 to
37 minutes each, and the harness wall budget is 9000 s. Run it alone, after the
frame-carry change, so the fingerprint matches the text measured. Regenerate the text
at measurement time; do not reuse byte counts or shas from older notes.

If the 8 GB memslot kills the run before a peak line prints, the harness records nothing.
Record nothing by hand, and say so.

## Notes

- In the record commit, also delete the hard-class original
  `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2-part1.md` and the
  overlapping `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2.md`
  (same measurement, its Status says to delete it on this commit). Then run
  `python3 tools/dangling_doc_refs.py --ratchet` and fix any citation it names.
- Do not copy generator byte counts from the docs into the record; they are not a peak.
