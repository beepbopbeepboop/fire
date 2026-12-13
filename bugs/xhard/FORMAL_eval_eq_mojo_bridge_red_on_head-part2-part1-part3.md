# FORMAL eval_eq bridge frame-carry part3 — PARKED cold-resume record (2026-12-13)

Parked 2026-12-13 under owner directive 2026-12-13: stop all fix work;
accumulated work lands to master as-is; this record is the resume point.
No new verification was run for this park, per the directive.

## Identity

- Stem: `FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3`
- Branch: `work/a20bi-formal-eval-eq-mojo-br`
- Worktree: `/Users/mrs/net/chatgpt/claude/a20-a20bi-formal-eval-eq-mojo-br`
- Claim: `a20bi-formal-eval-eq-mojo-br` (registered via `tools/control.py`
  by the parent session for 24h; NOT released or renewed by this worker)
- Original bug doc: `bugs/hard/<stem>` — deleted by the commit below,
  because its acceptance was already satisfied on master (see below).
  It does not exist in this worktree or, per the park directive, on
  master. Its content is not carried here verbatim; the landed record
  is in commit `6f6172a80`'s message and in the parent doc's SPLIT line.

## Commits on this branch

Base: `46764d85d` (check: formal-x86-cost-baseline passes; drop its
expect= marker).

1. `6f6172a80` — FORMAL eval_eq bridge frame-carry part3: already fixed
   upstream; delete its doc. Deletes the stem doc, removes its
   `bugs/hard/README.md` row, retargets the parent
   `…-part2-part1` SPLIT line to the three fixing commits, retargets
   `test_gate_doc_refs_fb6edb74_gain_is_retargeted` in
   `test_doc_refs_ratchet_regress.py` to a stays-gone pin, and
   regenerates `bugs/OPEN_WORK.md` (41 documents at that moment).
2. This park commit — adds only this xhard record. Hash is the commit
   that adds this file; see `git log` on the branch.

Working tree at park time: clean before this record (no uncommitted
source/test/doc changes remained; nothing was left uncommitted).

## What landed (already upstream; verified, not re-implemented)

The stem doc's three sub-parts were already on master when this worker
started, each having deleted its own subdoc:

- part1 `2cd60b206`: per-arm `{S}_arm<k>_frame` lemmas declared.
- part2 `b1c903927`: cont arm carries cite `{S}_arm<k>_frame`; the lemma
  states the epilogue's x30 load; pin
  `test_the_frame_carries_are_named_not_inline_simps` added.
- part3 `29925024b`: uncited `{S}_mem_frame` emission removed;
  `test_no_mem_frame_is_emitted_uncited` added in its place.

This worker's only change was therefore the closure: delete the parent
stem doc, fix its citations/index rows, retarget the one regress pin
that read the doc's text, and regenerate OPEN_WORK.

## Measured evidence (2026-12-12 runs, memslot `--gb 8 --label a20bi-formal-eval-eq-mojo-br`)

- Named Done-when pin `TestBridgeSimpset.test_the_frame_carries_are_named_not_inline_simps`:
  PASS, 1 test in 22.959 s, peak 0.4 GB. Zero inline
  `simp (disch := omega) [UInt64.toNat_sub, UInt64.toNat_add…]` in any
  `*_cont_*` declaration or the universal theorem for `seq2`/`bigbody`;
  every `hfr` carry cites a declared lemma.
- Full `TestBridgeSimpset`: 26/26 PASS (7.101 s in the bundled run),
  including `test_no_mem_frame_is_emitted_uncited` and
  `test_every_cont_arm_declares_an_arm_frame_lemma`.
- Generation sizes: `bigbody` 1,142,691 bytes (ceiling 1,149,819,
  `_mem_frame` count 0), `seq2` 426,208, `ifonly` 237,960,
  `elif3` 374,944, `condassign` 245,518. All fixtures generate.
- `tools/dangling_doc_refs.py --ratchet`: exit 0, no gains.
- `tools/formal_doc_index.py --check`: PASS (41 documents, at regen time).
- `test_doc_refs_ratchet_regress.py -k fb6edb74`: 1 passed.
- `test_readme_index_regression.py`, `test_readme_pin_regression.py`: PASS.

No generator/compiler code was changed by this worker, so no stdlib
compile was owed and none was run. No gate/bootstrap/native/full-check
was run, per standing instructions.

## Disposition against siblings

- Park directive states the sibling root workers a20bk / a20bj / a20bl
  are all on master now. Consistent with that, local `git log` on
  master shows the stack-landall merges `e5b320a67` (a20bj),
  `14db3c394` (a20bk), and `9cb8c9541` (a20bl). Those scopes were not
  redone here.
- The bigbody measurement sibling (`d2dc2ccb7`, refused peak record)
  and the refused-record entry rules were already landed before this
  worker started; untouched.
- This stem's parent (`…-part2-part1`) is sibling a20bj's scope; only
  its SPLIT line was annotated here, naming the three fixing commits.

## Remaining items

Nothing remains in this stem's scope except landing mechanics:

1. Land `6f6172a80` plus the park commit to master.
2. At landing, regenerate README/index/OPEN_WORK and re-run the
   ratchet (the park directive forbids touching them now; the
   `6f6172a80` OPEN_WORK regen reflects live claims at its moment and
   may need a fresh regen or conflict resolution against the sibling
   stack merges).
3. Integrator's heavy `bigbody` Lean verdict, explicitly not claimed
   here (the doc's own Done-when was generation-only; seq2 Lean was
   part2's secondary check, already recorded green in `b1c903927`).
4. Parent releases/expires the claim after landing. This worker did
   not release it.

If items 1–2 are done by the landing stack, this xhard record itself
should be deleted in that landing commit (it is a park record, not
open work), after confirming the ratchet is clean with it removed.

## Blockers

None. The only friction encountered was memslot queueing behind other
a20 lanes (the named pin initially waited ~9 min, then was admitted by
sneak/backfill and ran in 23 s); no machine/process intervention was
needed or performed.

## Unverified caveats

- No verification was re-run for this park (directive). The test
  results above are from the pre-commit runs on the same tree that
  produced `6f6172a80`; the only later change is this doc.
- `bigbody` Lean typechecking was not run by this worker and is not
  claimed; it is caveat 3 above.
- Sibling-on-master status (a20bk/a20bj/a20bl) is taken from the park
  directive and corroborated only by merge commit subjects in
  `git log`; their tests were not re-run here.
- This xhard file mentions the deleted stem by name; if the landing
  stack keeps it even briefly, the doc-refs ratchet/legal-index checks
  should be run with it present and with it removed (item 4).
