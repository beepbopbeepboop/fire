# FORMAL: each nested cont arm declares a named arm-frame lemma (part 1 of 3 of the frame-carry replan)

Part 1 of 3 of the replan of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3.md`
(replanned 2026-12-11). Parts 2 and 3 follow in `-part2.md` and `-part3.md`.

## Goal

Every nested-walk cont arm that carries an x30 fact (the `have hfr` emitted by
`_emit_cont_arm`, `formal/arm64_proof_gen.py`, ~L16818 on master) gets a generated
`{S}_arm<k>_frame` lemma, generic in the entry state `st`. It states the arm's exit
`sp` equals `st.sp`, and the arm's exit memory at the ret window's read offsets
(`_ret_window`) equals the entry memory. Its proof is the arm chain's block defs
unfolded plus the frame simp set, the same shape `_gen_block_walk_lemmas` already
uses for `{S}_ret_frame`.

This part moves the frame simp out of the cont into a declaration. It does NOT yet
remove the inline `have hfr` in the cont (part 2 does that).

Design choice (the owner may overrule): option (c) of the original doc's Status, a
per-arm lemma. It keeps `_FRAME_WORDS = (0, 8)` and the existing `{S}_mem_frame`
shape, and pays only for arms that carry the fact. The rejected option (b), widening
every `{S}_mem_frame` to the window words, grows `bigbody` and touches every block.

## Acceptance

- `seq2` and `bigbody` generated text: one `theorem <S>_arm<k>_frame (st : Arm64State)`
  per cont arm whose `have hfr` target is `{S_R}_qS{m_R - 1}`. Each states a `.sp = st.sp`
  conjunct and one `mem_read_u64` conjunct per window offset.
- The cont text itself is unchanged by this part: the inline `simp (disch := omega)
  [UInt64.toNat_sub, ...]` at the `have hfr` site is still there. Part 2 replaces it.
- `ifonly`, `elif3` and `condassign` generate byte-identical text before and after
  this part (measure with `len(text.encode())` and a `cmp` of the saved text).
- The generator raises, and does not emit an inline simp, when an arm's chain holds a
  block that is neither net-zero in `sp` nor the ret block.

## Done when

New test `TestBridgeSimpset.test_every_cont_arm_declares_an_arm_frame_lemma` in
`test_formal_eval_eq_mojo_bridge.py` (added in this part). It asserts, for `seq2` and
`bigbody`, that the `have hfr` target of every `_cont_` declaration names a declared
`_arm<k>_frame` theorem. Run:

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset.test_every_cont_arm_declares_an_arm_frame_lemma

Generation only (seconds, 0.2 GB). Also run the whole class, which must stay green
(21 of 21 on master at the time of the replan):

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset

## Notes

- The arm exit `E` in `_emit_cont_arm(j, chain, E, ...)` is written over the cont's
  own state, not over a generic `st`. Read `_emit_chain_steps` (~L16446) for how `E`
  is built from the chain's blocks, and restate the chain's exit as a function of `st`
  in the lemma's statement.
- `{S}_mem_frame` may be cited for the `.sp` conjunct when an arm composes its net-zero
  visits. Do not make that choice here: part 3 removes only the `_mem_frame` emissions
  that no carry cites, measured after part 2.
- Record the `bigbody` byte count before and after this part in the original doc's
  Status. The ceiling for the whole replan is 1 149 819 (measured on master, see the
  original doc's Status); part 3 checks it.
- This part does not depend on the ret-block citation in `_ret_and_terminal`
  (`have hfr_{R_bi}`). The arm lemma's proof is independent of it.
