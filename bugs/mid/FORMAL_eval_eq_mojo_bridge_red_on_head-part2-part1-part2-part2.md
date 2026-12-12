# FORMAL: the `_ret_and_terminal` frame carry cites the named `{S}_ret_frame` lemma (part 2 of 2 of the ret-block frame carry)

Part 2 of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2.md`
(replanned 2026-12-11). Depends on part 1 of this split, which has landed: the
`{S}_ret_frame` window lemma is now declared beside the ret block's `_adv`/`_eq`
(its doc is deleted with that fix, per the bug-doc rule). Without part 1 there
was nothing to cite.

## Goal

In `_emit_nested_conts` (`formal/arm64_proof_gen.py`, def near L16449), the `_ret_and_terminal`
helper (near L16511) proves `have hfr_{R_bi}` (the x30 frame carry) with an inline
`simp (disch := omega) [UInt64.toNat_sub, UInt64.toNat_add, mem_read_after_write_u64, ...]`
at about L16529-16533. Replace that inline simp with a citation of the block's `{S_R}_ret_frame`
lemma from part 1, after normalising the address with `simp only` plus `u64_ofNat_add`.

## Acceptance

- The `hfr_{R_bi}` proof is: `simp only [...]` for the unfold list (as today), then the address
  normalisation with `simp only [u64_ofNat_add]` if needed, then cites `{S_R}_ret_frame`
  (e.g. `exact {S_R}_ret_frame _` or the `.x30` projection of it). The full frame simp set is
  gone from this site.
- The `hx30` side condition and the `hjump_{R_bi}` derivation (`rw [hfr_{R_bi}, hx30]; native_decide`)
  are unchanged. Only the frame equality's proof changes.
- In the `seq2` fixture, no `simp (disch := omega) [UInt64.toNat_sub` text remains in the
  ret block's `_cont_` declaration.
- The x30 address is a sum of `+131072` and three `+16` steps in the unfolded goal, so a bare
  syntactic rewrite does not fire. Normalise first (`u64_ofNat_add`), as the Notes below say.

## Done when

New pin `TestBridgeSimpset.test_the_ret_block_frame_carry_is_named` in
`test_formal_eval_eq_mojo_bridge.py` (added in this part). For the `seq2` fixture, the `_cont_`
declaration containing the ret block's `hfr_` has no `simp (disch := omega) [UInt64.toNat_sub`
text in that frame carry, and cites a declared `*_ret_frame` lemma. Run:

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset.test_the_ret_block_frame_carry_is_named

Generation only (seconds, 0.2 GB). Red before (the inline simp is there), green after.

Secondary, not the gate: the seq2 Lean check under the 8 GB memslot, after `prooflib` is built
(`python3 tools/suite.py -j1 prooflib`):

    python3 tools/memslot.py --gb 8 --label seq2 -- python3 test_formal_eval_eq_mojo_bridge.py TestTheNestedMergeWalkTypechecks

(about 85 s, ~4 GB). If this Lean check fails, the part is not done: do not weaken the pin.

## Notes

- Design evidence (re-check against the current text): the ret block's pairs sit at
  base+{0,16,32,48,64}, so the reads are `st.sp + 131072 + {0..72}`, and x30 is at base+72 =
  `st.sp + 131144`.
- The ret block's `qT0..qT6` make no memory writes, so `(qS6 E).x30` depends only on `E.sp` and
  the ten words of `E.mem`. That is why one window lemma (part 1) suffices here.
- Leave `_emit_cont_arm`'s arm frame sites alone (part 3,
  `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3.md`).

## Status

Planned 2026-12-11 (replan of `...-part2-part1-part2`). No code change yet.
