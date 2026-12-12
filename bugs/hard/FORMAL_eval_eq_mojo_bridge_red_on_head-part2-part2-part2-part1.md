SPLIT: FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part1-part1 (the mid duplicate ...part2-part2-part2-part1-part1 was deleted at the 2026-12-12 consolidation; the part named here carries its work)

# FORMAL: record the `bigbody_proof` peak with its text fingerprint (replan of part 2-part2-part2)

Part of the replan of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2.md`.
That doc is the measurement step only. Its sibling tests (freshness pin, ceiling
policy, registration boundary) and the harness refusal rules have already landed,
so nothing light remains to split off: this part is the one remaining measurement
and its record commit. It is filed at easy because its Done-when is a cheap,
Lean-free test; the run itself is heavy (see Measurement).

Depends on the frame-carry shrink, whose own doc was deleted with the fix that
landed it (`c7cb3e0c5`): the shrink changes the generated text, so a peak
measured before that commit is stale. The ceiling registration in
`formal/lean.py::PROOF_MEMORY_MB` is
`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3.md`, not this part.

## Goal

Measure `bigbody_proof` once, on the post-frame-carry text, and commit the record
to `formal/proof_memory_peaks.json`: `peak_rss_mb` from the memslot/memcap peak
line, `mem_limit_mb` 8192, `text_sha256` of the exact text Lean read, and the
usual fields.

## Acceptance

- `formal/proof_memory_peaks.json` gains a `bigbody_proof` record with every field
  `validate_record` requires: `stem`, `returncode`, `peak_rss_mb`, `wall_s`,
  `lean_version`, `mem_limit_mb`, `ran_at`, `text_sha256`.
- The record's `text_sha256` equals the sha256 the current emitter produces
  (`tools/measure_proof_peaks.py::text_sha256` over `formal/bridge_proof.py::generate_proof`
  output), so a later emitter change makes the record visibly stale.
- The peak comes only from the wrapper's printed peak line. A run ended on the wall
  limit, or one with no peak line, records NOTHING (the harness already refuses both:
  `measured_peak_mb`).
- Whether `bigbody` then passes Lean with 0 sorries is NOT claimed here; that is the
  integrator's `formal_sweep` verdict.

## Done when

`TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh` in
`test_formal_lean_proof_memory_ceiling.py` passes (it exists today and is red with
the message "no bigbody_proof record"; it goes green when the record is committed):

    python3 tools/memslot.py --gb 8 --label bigbody-fresh -- python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh

Pure Python, no Lean process; seconds.

## Measurement (heavy)

    python3 tools/measure_proof_peaks.py bigbody_proof

This is ONE heavy Lean elaboration under `memslot --gb 8` with `-M 8192`
(sibling stems took 26 to 37 minutes each; `bigbody` is larger; harness wall budget
9000 s). A light worker must NOT run it. If the controller has not allowed a heavy
run, finish `CONTROL-STATUS: PARTIAL` with that command named under NOT DONE for the
integrator. If the 8 GB memslot kills the run before a peak line prints, the harness
records nothing: record nothing by hand either, and say so.

Run it alone, after the frame-carry sibling has landed, so the fingerprint matches
the text measured. Regenerate the text at measurement time; do not reuse any
byte count or sha from earlier notes (they go stale as the emitter moves).

## Notes

- Once the record is committed, delete the parent doc
  `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2.md` in the same
  commit and run `python3 tools/dangling_doc_refs.py --ratchet`, fixing any citation it names.
- Do not copy generator byte counts from the parent doc's Status into the record;
  they are not a peak.

## Status (2026-12-11, light worker)

- Frame-carry sibling is on master (`039a09d64` "mem_frame claims only the frame words a block leaves alone", landed as `aeadcc85d`), so the measurement precondition holds.
- Done-when test is still red: `python3 tools/memslot.py --gb 8 --label bigbody-fresh -- python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh` fails with "'bigbody_proof' not found" (no `bigbody_proof` record in `formal/proof_memory_peaks.json`).
- Dry run of the measurement (starts nothing): `python3 tools/measure_proof_peaks.py --dry-run bigbody_proof` prints the lean argv under `memslot --gb 8 --minutes 149`, `-M 8192`, `-T 200000`.
- Not done: the measurement itself is one heavy Lean elaboration (sibling stems took 26-37 min each; harness wall budget 9000 s). A light worker must not run it, so no record was written and none was hand-entered.
- Next step for the integrator, run alone: `python3 tools/measure_proof_peaks.py bigbody_proof`, then commit the record it writes, delete `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2.md` in the same commit, and run `python3 tools/dangling_doc_refs.py --ratchet`. Delete this doc only in that commit, once the named test passes.
