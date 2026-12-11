SPLIT: FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2-part1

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

## Status

### 2026-12-10 -- partial: freshness pin landed; measurement NOT done (heavy, integrator)

**Landed this round** (`test_formal_lean_proof_memory_ceiling.py`):

- `TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh`, this
  doc's Done-when test: asserts the `bigbody_proof` record exists in
  `formal/proof_memory_peaks.json` and its `text_sha256` equals the current
  emitter's fingerprint. RED today, with exactly that message (no record) --
  per this doc's Done-when, red until the record is committed.
- `test_bigbody_freshness_accepts_a_record_of_the_current_text`: a synthetic
  record carrying the current fingerprint passes the same check, so the red
  above is the missing record, not a broken comparison.
- The wide_expr-only helpers are generalised to any stem
  (`_current_text_sha(stem)`, `_check_record_fresh(stem, rec)`); the wide_expr
  tests keep their behaviour (real record still red for the pre-existing
  reason -- it carries no `text_sha256`; synthetic acceptance still passes).

**Verified** (each under `python3 tools/memslot.py --gb 8 -- ...`, no Lean):

- The four freshness tests: 2 pass (both synthetic acceptances), 2 fail as
  expected (bigbody: no record yet, intended; wide_expr: pre-existing stale
  record, unchanged message).
- The rest of the file (per-proof ceiling, table-matches-record, resolver,
  bridge-harness stem): 8/8 pass.

**Current state, measured generation-only on this tree** (deterministic
across two runs, 0.1 GB peak; regenerate at measurement time, do not reuse):

- `measure_proof_peaks.STEMS` includes `bigbody_proof` via the bridge lane
  (the harness part landed, commit `c7cb3e0c5`).
- Generated text: 5,077,252 bytes, 35,791 lines,
  `text_sha256` = `3693781d93b8dbbc1a99fb8e602e731b289d4fbc88996e60217f4f54b24fcd10`.
  This differs from the byte figures in the frame-carry sibling's planning
  rounds (measured on its branch base); the emitter has moved since, which
  is why the freshness test regenerates instead of trusting a stored number.
  These figures are NOT a peak record and must not be copied into
  `formal/proof_memory_peaks.json` -- no peak was measured.
- `formal/proof_memory_peaks.json` has only `list_literal_index`,
  `wide_expr`, `wide_recv`; `bigbody_proof` is absent there and in
  `formal.lean.PROOF_MEMORY_MB`, so `proof_memory_mb("bigbody_proof.lean")`
  still resolves to the corpus default 6144.
- The generated text carries 22 emitted `{S}_mem_frame` lemmas (the
  frame-carry sibling's step 1, landed).

**Why the measurement was not run this round** (two independent blockers):

1. It is the heavy run this doc's Measurement section reserves for the
   integrator: one Lean elaboration of the full proof under an 8 GB
   memslot (sibling stems took 26-37 minutes; `bigbody` is larger, harness
   wall budget 9000 s). A light worker must not run it.
2. Ordering: the frame-carry sibling part has not landed. Its doc is still
   open, its Done-when pin is not in the tree, and only step 1 (emit the
   per-block lemmas) has landed -- the sites still change when it lands, so
   a peak measured now would fingerprint today's text and go stale on
   arrival, wasting the one heavy run.

**Exact next steps** (integrator, once the frame-carry sibling has landed):

1. `python3 tools/measure_proof_peaks.py bigbody_proof` -- alone; the
   harness itself wraps Lean in `memslot --gb 8` with `-M 8192` and reads
   the peak from the wrapper's printed line. If the run is wall-killed or
   prints no peak line, the harness records nothing: record nothing by
   hand either.
2. Commit the written `bigbody_proof` record (harness-validated fields:
   `stem`, `returncode`, `peak_rss_mb`, `wall_s`, `lean_version`,
   `mem_limit_mb` 8192, `ran_at`, `text_sha256`).
3. Run the Done-when test above; it must pass. Delete this doc in that
   same commit (plus `python3 tools/dangling_doc_refs.py --ratchet`).
   Registering the ceiling in `PROOF_MEMORY_MB` from the measured peak is
   the sibling part 3's job, not this one's.
