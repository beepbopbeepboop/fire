# FORMAL: the ret block's frame carry cites the chain's declared `{S}_win_frame` lemmas, not an inline simp (part 2 of 2 of the ret-block frame carry replan)

Part 2 of 2 of the replan of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2-part2.md`
(replanned 2026-12-11). Depends on part 1 of this split
(`bugs/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2-part2-part1.md` — the
`{S}_win_frame` emitter) and on part 1 of the parent split (landed `77621612a`:
`_ret_window`, `{S}_ret_frame`).

## Goal

In `_ret_and_terminal` (`formal/arm64_proof_gen.py`, L16654 on this tree), replace the
`have hfr_{R_bi}` proof's inline frame simp (L16672-16677: `simp only [_unfold]` then
`simp (disch := omega) [UInt64.toNat_sub, UInt64.toNat_add, mem_read_after_write_u64,
mem_read_after_write_u64_ne, mem_read_two_writes_same]`) with a citation of the chain's
window facts: per `hsid_` visit in chain order, one `rw` of the block's `{S}_mem_frame.1`
(its exit `sp`) and its `{S}_win_frame` (the window word) — the chain composition, then
`rfl`. No inline frame simp remains in the `_cont_` declaration.

The goal's real content (measured, parent doc's Status) is the guard chain's stack push
versus the ret block's read window. The ret block writes no memory, so nothing about the ret
block itself needs proving; the fact that is needed is "every block between the merge entry
and the ret leaves the ret block's read window alone" — the `{S}_win_frame` facts part 1
declares. The ret carry is NOT closed by citing the ret block's `{S}_ret_frame`: that
lemma's memory conjunct is `X = X` by definitional unfolding (the deep defeq only fails on
`maxRecDepth`), so `exact`/`rw` of it closes nothing; the two sides of the carry's goal
differ by the chain's push, which only the chain's facts supply. The inline simp set at the
site is what strips the chain's writes today; the citation cannot be added beside the same
simp — the writes have to be discharged by a named lemma.

The form verified on this tree family for `seq2` (single net-zero chain block b8; Lean rc 0
with no `sorry`, generation + kernel, ~7 s):

    rw [hsid_8]
    simp only [<ret defs>, arm64_reg, arm64_set_reg, arm64_set_reg_reg_eq,
               UInt64.sub_add_cancel]
    rw [show (seq2_b8_qT5 st).sp = st.sp from (seq2_b8_mem_frame st).1]
    rw [b8_win_frame st]

For a longer chain — bigbody's ret carry (`hfr_40`, in `bigbody_cont_6`) composes FIVE
visits (b20→b24→b28→b32→b36, measured on this tree) — one `(sp, window-memory)` pair per
`hsid_` visit in chain order (`rw` composes them; `Eq.trans` is the same argument if the
forms need to be named). The five-visit composition is an untested extension of the
kernel-verified single-visit form; if the in-place emission misfires, build it in the
standalone harness first (the parent doc's method: `formal/lean.py`'s launcher, the
`_mem_frame`/`win_frame`/carry lemmas copied verbatim out of the generated proof).

The x30 side condition and the `hjump_{R_bi}` derivation (`rw [hfr_{R_bi}, hx30];
native_decide`) are unchanged; the hit and the terminal value flow are untouched.

## Acceptance

- The `_cont_` declaration that contains the ret block's `hfr_` has no
  `simp (disch := omega) [UInt64.toNat_sub` text in the frame carry, and its `hfr_` proof
  cites a declared `*_win_frame` lemma.
- The composition is per-visit: one `{S}_mem_frame.1` rw (exit `sp`) + one `{S}_win_frame`
  rw (window word) per `hsid_` visit, in chain order.
- The same holds for bigbody's `hfr_40` (the five-visit chain): the emitter is
  program-generic; verify bigbody's generated text in the same generation run (no inline
  simp, cites the five visited blocks' win_frames) even though the pin below is seq2-only.
- If a chain block has no `{S}_win_frame` (window not clear, writes not all placed, or the
  run not net-zero), the generator raises at the site — it does NOT emit an inline simp, and
  the pin is not weakened to match.
- The arm carries are NOT this part: `_emit_cont_arm`'s inline simps (seq2_cont_1 ×2,
  bigbody cont_5..cont_1 ×2 each) stay inline; part 3
  (`bugs/mid/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3-part2.md`) composes the
  same `win_frame`s for them.

## Done when

New pin `TestBridgeSimpset.test_the_ret_block_frame_carry_is_named` in
`test_formal_eval_eq_mojo_bridge.py`: for the `seq2` fixture, the `_cont_` declaration that
contains the ret block's `hfr_{R_bi}` (the ret block is the one the proof's `{S}_ret_frame`
names — b12 for seq2; the arm carries' bare `have hfr :` sites are not it) has

- no `simp (disch := omega) [UInt64.toNat_sub` text in the frame carry, and
- an `hfr_` proof that cites a declared `*_win_frame` lemma (the lemma is declared in the
  same generated text).

Run:

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset.test_the_ret_block_frame_carry_is_named

Generation only (seconds, 0.2 GB). Red before (the inline simp is at L16675-16677 and no
`*_win_frame` exists), green after. Also run the whole `TestBridgeSimpset` class, which must
stay green.

Secondary, not the gate: the seq2 Lean check under the 8 GB memslot, after `prooflib` is
built (`python3 tools/suite.py -j1 prooflib`):

    python3 tools/memslot.py --gb 8 --label seq2 -- python3 test_formal_eval_eq_mojo_bridge.py TestTheNestedMergeWalkTypechecks

(about 85 s, ~4 GB). It is BLOCKED-ON by
the seq2 nested-walk dead-guard bug, `bugs/mid/FORMAL_seq2_nested_walk_guard_native_decide_free_variables.md` — red on `master`
before any frame-carry work (measured; reproduced on `3622fc18f` and `86b0bf2f4`;
`TestBridgeSimpset` green beside it), so it is not a witness for any part of the frame-carry
family until that is fixed. If it fails because of this part, fix the statement or the
composition; do not weaken the pin.

## Notes

- The carry's goal, verbatim from Lean's `trace_state` after the unfold simp then
  `UInt64.sub_add_cancel` (seq2, parent doc's Status):

      mem_read_u64
        (mem_write_u64 (mem_write_u64 st.mem (st.sp - 16).toNat (st.x20 + 0))
          (st.sp - 16 + 8).toNat st.x2)
        (st.sp + 131072 + 16 + 16 + 8).toNat
      = mem_read_u64 st.mem (st.sp + 131072 + 16 + 16 + 8).toNat

  The two addresses are already the SAME term; the difference is the guard chain's push
  (block 8's `qT1`, `sp - 16` / `sp - 8`). The ret block's reads are 131 112 bytes above
  `st.sp`, which is why the frame step is needed at all — and why a fact about the ret
  block cannot supply it.
- Address spelling (load-bearing; part 1's doc carries the full note): the `win_frame`
  lemma's address must match the site's unfolded address under `rw` — the defs' spelling is
  `st.sp + UInt64.ofNat {base} + {off}` with `{off}` a plain numeral; a different spelling
  fails with "Did not find an occurrence".
- The `.sp` citation form: the block's `{S}_mem_frame` is stated over the exit expression
  WITH its pc update (`(({ exit_expr with pc := ... })).sp = st.sp`); the site's state has a
  different pc, so cite it through `show (qT5 st).sp = st.sp from (…_mem_frame st).1` (the
  `.sp` projection of a structure literal reduces definitionally).
- Keep `{S}_mem_frame`'s `.sp` conjunct even though the composition cites only `.1` — the
  memory conjuncts' retirement is part3-part3's, not this part's.
- Record the bigbody byte figure before/after in this doc's Status (plan step 5).
- Family coordination: part3-part2
  (`bugs/mid/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3-part2.md`) lists the ret
  carry site in its Goal but defers it to this split (its Notes: "Until it lands, the pin
  stays red on the ret-block sites"). If part3-part2 lands first, the ret sites stay inline
  and its pin stays red until this part lands; if this part lands first, that doc's ret
  bullet is already done. Its Goal bullet 2 ("cite the ret block's `{S}_ret_frame`") is
  superseded by the measured Decision above — the ret site's citation is the win_frame chain
  composition, not `{S}_ret_frame`. Do not weaken either pin to make the other green.
