SPLIT: FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part1, FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part2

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

## Status (2026-12-11)

PARTIAL. The red pin is landed and still red for the documented reason: nothing
in this part is registerable until `bigbody_proof` has a measured record. This
round landed the registration MECHANISM and pinned the decision boundary, all
cheap and Lean-free; the measurement itself remains the one heavy step, and a
light worker must not run it.

What landed this round (each new test fails on the pre-change tree):

- `tools/measure_proof_peaks.py::registration_line`: after writing a record the
  harness now prints the exact `PROOF_MEMORY_MB` decision that record implies —
  either `PROOF_MEMORY_MB["<stem>"] = <ceiling>` (with the peak, margin and
  rounding it came from) or `stays out of PROOF_MEMORY_MB` when
  `proof_ceiling_mb(peak)` is `None`. It also says when `formal/lean.py`'s
  current value disagrees, so a measured stem cannot be committed and then
  silently checked at `LEAN_MEMORY_MB`. Pinned by
  `TestRegistrationVerdict` in `test_measure_proof_peaks.py`.
- `TestMemoryCeilingTableMatchesRecord.test_bigbody_registration_boundary` in
  `test_formal_lean_proof_memory_ceiling.py` pins the exact flip so the
  measurement's outcome needs no re-derivation: peak 6554 MB -> entry 8192;
  peak 6555 MB -> `None`, stem stays out; a wrapper breach at 8192 MB also
  stays out.
- Current emitter baseline for `_generate("bigbody_proof")` on this branch
  (pre frame-carry shrink): 35,791 lines / 5,077,252 bytes, `text_sha256`
  `701d74b4e56b642894df05170b71d81486b39cda85531e7c69c3fe4b43721fc5`,
  1.9 s / 0.2 GB. The shrink will change this fingerprint; the record must be
  measured after it.

Blockers, current (checked on master 73bbb14bf; 2026-12-11):

1. Part 1 (the harness) is LANDED: `BRIDGE_STEMS = {"bigbody_proof":
   "bigbody"}` and `STEMS` includes it (c7cb3e0c5); `--dry-run` prints a
   `bigbody_proof` argv, and `test_bigbody_stem_is_measurable_through_bridge_lane`
   passes. Nothing is owed here.
2. NOT fully landed: the frame-carry shrink, split into the three docs
   `bugs/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-{part1,part2,part3}.md`
   (split in 03ab38cb7 / fc38ed5d8). Re-checked 2026-12-11 against master
   b4e0fdc89: part 1 IS landed (c42edd88e, "nested-merge walk plans its
   _cont_K chain again (part 1 of 3)"); parts 2 and 3 are NOT (their docs still
   say "Planned 2026-12-10 ... No code change yet"). The peak must be measured
   AFTER all three land or its fingerprint is stale on arrival.
3. NOT landed: the `bigbody_proof` record in `formal/proof_memory_peaks.json`
   (3 entries today: `list_literal_index`, `wide_expr`, `wide_recv`). This is
   ONE heavy Lean run (`python3 tools/measure_proof_peaks.py bigbody_proof`,
   MEASURE_WALL_S 9000, `memslot --gb 8`). The doc that owns it is
   `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2.md`.

Exact next step (integrator, or a lane allowed a heavy run):

1. Land part2-part1-part{1,2,3} so the generated text stops changing.
2. Run `python3 tools/measure_proof_peaks.py bigbody_proof` ALONE under the
   memslot wrapper. A wall-killed run records nothing (re-run); a memcap MEMORY
   breach IS the measurement and records its peak.
3. Apply the `registration:` line the harness prints. If it names an entry, add
   that entry to `PROOF_MEMORY_MB` in `formal/lean.py`. If it says the stem
   stays out (peak > 6554 MB, which includes an 8 GB breach), change nothing in
   `formal/lean.py` and record the peak here. Do not hand-edit a peak the
   wrapper did not print.
4. Run
   `python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_bigbody_ceiling_matches_policy`.
   `test_table_matches_the_measured_peaks` starts checking the same record the
   moment it lands, so a record committed without its entry also fails the file.
5. In that commit, `git rm` this doc and run
   `python3 tools/dangling_doc_refs.py --ratchet`.

Re-checked 2026-12-11 against master 2a3d73e3b (light worker, this round):

- Done-when test `TestMemoryCeilingTableMatchesRecord.test_bigbody_ceiling_matches_policy`
  is still RED, for blocker 3 only: `formal/proof_memory_peaks.json` on master
  holds `list_literal_index`, `wide_expr`, `wide_recv` and no `bigbody_proof`.
- Blocker 2 unchanged: `...part2-part1-part2.md` and `...part2-part1-part3.md`
  still say "No code change yet" on master. Part 1 (c42edd88e) is the only
  frame-carry piece landed. Neither is claimed by another lane (`control.py
  claims`), so they are the next owner's work, not this doc's.
- The measurement in step 2 above is a Lean run that needs the 9000 s budget
  and is outside a light worker's remit. Nothing in this doc is closable by a
  light round until it runs. Step 1 (parts 2 and 3) is a prerequisite for
  step 2, because a measurement taken before they land is stale on arrival.

Next owner, in order: land `part2-part1-part2` and `part2-part1-part3`
(each has its own Done-when test), then run step 2 alone under memslot, then
steps 3-5 here.

Pre-existing, unrelated to this part: `test_wide_expr_record_is_fresh` is red on
this tree (the `wide_expr` record predates `text_sha256`). Its fix is a
re-measurement of `wide_expr` (the over8GB-part4-part1 doc), not this change.

## Status update (2026-12-11, landing of work/bug-formal-eval-eq-mojo-bridge-red-on-he-4)

Landed on this branch: the registration mechanism (`registration_line` in
`tools/measure_proof_peaks.py`, printed after every measured write) and the
`TestRegistrationVerdict` tests in `test_measure_proof_peaks.py`, plus
`test_bigbody_registration_boundary` in `test_formal_lean_proof_memory_ceiling.py`.
Verified: `test_measure_proof_peaks` 16/16 OK; the boundary test OK.
`test_bigbody_ceiling_matches_policy`, `test_bigbody_record_is_fresh` and
`test_wide_expr_record_is_fresh` still FAIL, as documented above (the record and
the frame-carry parts are not landed). The bug itself stays open; its next step
is unchanged.
