# FORMAL: nested-walk frame carries are inline frame-step simps; name them per block (part 1 of 3)

Part of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2.md`
(step 4's remainder after rounds 11-15 landed the walk). Depends on nothing.
Part 2 (peak measurement + ceiling registration) depends on this part.

## Goal

Replace the inline frame-step simps in the nested walk with named per-block
carry lemmas declared once, so the kernel checks small lemma applications at
each arm instead of re-proving memory address disequalities inside every
continuation. Measured on this tree (generation only): the generated
`bigbody_proof.lean` (1 275 244 bytes, 17 468 lines) contains 11 copies of

    simp (disch := omega) [UInt64.toNat_sub, UInt64.toNat_add,
      mem_read_after_write_u64, mem_read_after_write_u64_ne,
      mem_read_two_writes_same, ...]

all inside the `bigbody_cont_1`..`bigbody_cont_6` declarations and the
universal theorem. Round 13 measured Lean's 6144 MB ceiling firing at
`cont_1` + the theorem (peak 6.1 GB): the elaboration cost is these frame
steps, not the declaration sizes (`cont_1` is the smallest cont at
13 299 bytes). Round 14 names this frame-step simp as the shrink candidate.

## Acceptance

- Generated `bigbody_proof.lean` contains zero inline frame-step simps of the
  form above in the `*_cont_*` declarations and the universal theorem; each
  former site cites a top-level lemma declared once per block.
- Generated `bigbody_proof.lean` bytes do not grow past the baseline the
  worker re-measures on its base tree (1 275 244 bytes today).
- The other fixtures (`ifonly`, `elif3`, `condassign`) still generate, and
  the landed Done-when pin
  `TestBridgeSimpset.test_the_universal_proof_walks_blocks_once_not_per_leaf`
  still passes.
- Out of scope, by the landed design: shapes the walk planners decline
  (loops, calls, contracts, short-circuit branches, range-loop heads, svc
  assumptions, multi-arg entries) keep the DFS; `lib/Refine.lean`'s
  `walk_sound`/`block_refines` stubs are not needed (round 11: the walk emits
  `rec1_glue_gen`/`go_exit_step` applications) and must not be implemented
  here.

## Done when

New pin `TestBridgeSimpset.test_the_frame_carries_are_named_not_inline_simps`
in `test_formal_eval_eq_mojo_bridge.py` (added in this part). Run:

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset.test_the_frame_carries_are_named_not_inline_simps

Generation only (measured 0.3 GB / ~5 s for the bridge fixtures). It asserts
no `simp (disch := omega)` frame-step text remains in the `bigbody_cont_*`
or universal declarations and that each carry cites a declared lemma. Red on
today's generator (11 sites), green after.

## Notes

- Emitter sites: `_emit_nested_conts` and the nested theorem body in
  `formal/arm64_proof_gen.py` (find by name; line numbers drift). The x30
  carry is over the ret block's exit state under an opaque entry state, with
  `sp` (register 31) a per-merge literal making every address closed
  (round 11 design); the existing `{S}_frame_x{R}` facts cover condition
  registers only and do not cover the epilogue's x30-from-memory restore.
- Secondary verification for the worker's report (not the Done-when): the
  `seq2` nested-walk Lean witness
  `TestTheNestedMergeWalkTypechecks` under `tools/memslot.py --gb 8`.
  `bigbody`'s own Lean verdict stays the integrator's heavy run (part 2).
- If a site provably cannot be named, stop at PARTIAL with the measurement
  recorded; do not weaken the pin to match the inline simp.
