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

### 2026-12-11 -- planning round: STOP-and-report per the Prerequisite rule; no measurement, no record

Neither frame-carry prerequisite has landed on master, so this doc's own rule
applies: "If either is not landed when you start, STOP and report; do not
measure." Measuring today would fingerprint text the prerequisites are about
to change and waste the one heavy run. No record was written, and none was
hand-entered. Everything below was measured on master c70b2ded2 (this
branch's base); the next round should re-measure before acting (line numbers
and byte counts drift).

**Prerequisite state (the two docs this part waits on).**

- Frame-carry part 1 of the split IS on master (`c42edd88e`, "nested-merge
  walk plans its _cont_K chain again"): the walk now emits conts -- `bigbody`
  has 6 `_cont_` declarations today.
- Prerequisite 1, `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2.md`:
  SPLIT in half. Sub-part 1 (emit the `{S}_ret_frame` window lemma) landed
  (`77621612a`, its doc deleted with the fix); sub-part 2
  (`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2-part2.md`,
  the `_ret_and_terminal` site citing that lemma) is OPEN -- its Status still
  says "No code change yet", and it is unclaimed in `control.py claims`.
  Verified in the emitter: `formal/arm64_proof_gen.py` `_ret_and_terminal`
  (def L16621) still proves `have hfr_{R_bi}` with the inline
  `simp (disch := omega) [UInt64.toNat_sub, ...]` at L16642; it does not cite
  the `{S}_ret_frame` lemma that L8613 now emits.
- Prerequisite 2, `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3.md`:
  OPEN -- its Status ends "no code change. Blocked on part 2", and it is
  unclaimed. Its sites are still inline: `_emit_cont_arm` (def L16782) proves
  `have hfr` with the inline simp at L16821, and the uncited `{S}_mem_frame`
  lemmas below are its remove-or-cite scope.
- A THIRD, unrelated emitter change also landed and moved the text:
  `039a09d64` / landed `aeadcc85d` ("mem_frame claims only the frame words a
  block leaves alone"). It is NOT the frame-carry shrink and does not satisfy
  this doc's prerequisites (see the coordination flag below).

**Current generated-text baseline (generation only, no Lean; 0.1 GB).**
Recipe: generate via `formal.bridge_proof.generate_proof(tmp, PROGRAMS["bigbody"], "bigbody")`
and read the file; counts by regex over the text.

- `bigbody_proof.lean`: 1 149 819 bytes, 15 109 lines,
  `text_sha256` =
  `b50187836dc835fe278ed61d8e95d75e5797fc3848346e56cc1e30cafd829318`.
  Do NOT reuse this fingerprint at measurement time -- regenerate.
- 22 `{S}_mem_frame` lemmas declared, 22 uncited; 1 `{S}_ret_frame` declared,
  uncited; 6 `_cont_` declarations; 11 inline frame-step simps INSIDE the
  conts (34 in the whole text); 0 conts citing a declared frame lemma.
- The text is still in flux: 1 147 779 bytes on master e18471f3d (per the
  part-3 doc's Status) vs 1 149 819 now, after `77621612a` added the
  `_ret_frame` lemma. This is exactly the staleness the Prerequisite rule
  exists to prevent: a record measured now goes red (`test_bigbody_record_is_fresh`
  compares `text_sha256` against the current emitter) the moment either
  prerequisite lands.

**Done-when test state (run this round, under memslot, pure Python).**

    python3 tools/memslot.py --gb 8 --label bigbody-fresh -- python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh

RED with exactly the documented reason -- "formal/proof_memory_peaks.json has
no bigbody_proof record" (the file holds `list_literal_index`, `wide_expr`,
`wide_recv` only) -- not a stale-fingerprint failure. The pin is sound; the
record is what is missing.

**Harness readiness (nothing started this round).**

    python3 tools/memslot.py --gb 8 --label bigbody-dryrun -- python3 tools/measure_proof_peaks.py --dry-run bigbody_proof

prints the measurement argv: `memslot.py --gb 8 --minutes 149 --label
measure-bigbody_proof -- lean -j 4 -M 8192 -T 200000 <generated
bigbody_proof.lean>`. The real run is the heavy step this doc reserves: one
Lean elaboration, wall budget 9000 s (`MEASURE_WALL_S`), 8 GB memslot; sibling
stems took 26-37 min each. A light worker does not run it (this doc's
Measurement rule and the controller's task routing both send heavy
verification to the integrator). A wall-clock kill records nothing (re-run); a
memcap MEMORY breach IS the measurement and records its peak. No `registration:`
line exists yet (no run has happened), so the sibling part 2 has nothing to
read.

**Coordination flag for the controller (decide before spending the heavy run).**
Two live lanes request the SAME measurement with different prerequisite
readings: this doc (claimed by `bug-formal-eval-eq-mojo-bridge-red-on-he-3`)
names the two frame-carry docs above and says STOP until they land, while
`bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2-part1.md`
(replan of part2-part2-part2, claimed by
`fix-replan-formal-eval-eq-mojo-bridge-red-on-head-p`) treats `039a09d64` /
`aeadcc85d` as having landed the frame-carry shrink and records "the
measurement precondition holds". The measurements above show that looser
reading is wrong for this doc's prerequisites: the shrink's sites are still
inline simps and its lemmas still uncited. If the heavy run is spent on
today's text under that reading, the record is stale on arrival (the two open
prerequisites change the text) and the freshness test goes red again -- the
run is wasted. The controller should (a) pick ONE measurement lane and
dedupe the two docs, and (b) decide whether the prerequisites land first (this
doc's rule) or the run is accepted with re-measure risk, and only then assign
the heavy run.

**Exact next steps, once the ordering decision is made and the prerequisites
have landed (or the controller explicitly accepts measuring anyway):**

1. Run ALONE, under the wrapper, with nothing else in flight on the lane:

       python3 tools/memslot.py --gb 8 --label bigbody-measure -- python3 tools/measure_proof_peaks.py bigbody_proof

2. Record the printed `registration:` line in this doc's Status (the decision
   the sibling part 2, `bugs/mid/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2.md`,
   will apply). Do not hand-edit a peak the wrapper did not print.
3. Commit `formal/proof_memory_peaks.json` (and this doc's Status) together
   with the registration the line names, per this doc's Notes: the record must
   land with its `PROOF_MEMORY_MB` entry (the sibling part 2's job -- this
   part does not change `formal/lean.py`) or with the stays-out outcome, in
   the SAME commit. `test_table_matches_the_measured_peaks` checks every
   record against the table the moment it lands, so a record whose ceiling is
   not `None` committed without its entry fails that test until the sibling
   catches up; a stays-out record (ceiling `None`) needs no entry and passes
   on its own.
4. Run the Done-when test above; it must pass. Delete this doc in that same
   commit (per the sibling part 2's Steps, the parent and part docs go with
   it) and run `python3 tools/dangling_doc_refs.py --ratchet`, fixing any
   citation it names.
