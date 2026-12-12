# FORMAL: the cont arm and ret block carries cite named lemmas, not inline simps (part 2 of 3 of the frame-carry replan)

Part 2 of 3 of the replan of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3.md`
(replanned 2026-12-11). Depends on part 1 (landed 2026-12-11: the `{S}_arm<k>_frame` lemmas this part cites,
`formal/arm64_proof_gen.py::_arm_frame_term` / `_gen_arm_frame_lemma`, pinned by
`TestBridgeSimpset.test_every_cont_arm_declares_an_arm_frame_lemma`). Part 3 follows in `-part3.md`.

## Goal

Replace the two inline frame carries in the nested walk's cont text with citations:

- `_emit_cont_arm`'s `have hfr` (`formal/arm64_proof_gen.py`, ~L16818, simp at ~L16821):
  cite the arm's `{S}_arm<k>_frame` from part 1, composed along the arm chain's
  `hsid_<bi>` visits as `_emit_chain_steps` already names them (`hc_<bi>`), with `Eq.trans`.
- `_ret_and_terminal`'s `have hfr_{R_bi}` (~L16639, simp at ~L16642): cite the ret
  block's `{S}_ret_frame` (declared by part 2 of the original split; it is on master at
  `_gen_block_walk_lemmas`, ~L8613). Use `simp only [_unfold]` for normalisation, as the
  doc's Status describes.

The `hx30` side condition and the `hjump_` derivation do not change.

## Acceptance

- `seq2` and `bigbody` generated text: zero occurrences of
  `simp (disch := omega) [UInt64.toNat_sub, UInt64.toNat_add` inside any `*_cont_*`
  declaration or the universal theorem. The only copies left are inside the lemma
  proofs that state the frame facts.
- Every arm's frame carry names a declared lemma: an `{S}_arm<k>_frame` or the ret
  block's `{S}_ret_frame`.
- Memoised per base state and reset per cont, as the composition needs.
- If a site cannot be named, the generator raises. It does not emit an inline simp,
  and the pin is not weakened to match.

## Done when

New pin `TestBridgeSimpset.test_the_frame_carries_are_named_not_inline_simps` in
`test_formal_eval_eq_mojo_bridge.py` (added in this part). It asserts the zero-inline-simp
condition above for `seq2` and `bigbody`, and that each carry cites a declared lemma. Run:

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset.test_the_frame_carries_are_named_not_inline_simps

Generation only (seconds, 0.2 GB). Red on master before this part: 3 inline simps in
`seq2` (`seq2_cont_2` ret carry, `seq2_cont_1` two arm carries) and the `bigbody`
cont carries (per the original doc's Status). Green after. Also run the whole
`TestBridgeSimpset` class, which must stay green.

## Notes

- Dependency that is NOT in this part: the ret carry's citation needs part 2 of the
  original split, `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2.md`.
  That doc's SPLIT line names two parts (`...-part2-part1-part2-part1`, `...-part2`)
  that are not on disk, so no easy part currently carries the ret citation. Until it
  lands, the pin stays red on the ret-block sites. Stop at `CONTROL-STATUS: PARTIAL`
  with the arm-carry part landed and committed, and record that the ret sites are the
  remaining red. Do not weaken the pin.
- The `{S}_mem_frame` lemmas are not cited by this part. Leave their emission alone;
  part 3 decides them.
