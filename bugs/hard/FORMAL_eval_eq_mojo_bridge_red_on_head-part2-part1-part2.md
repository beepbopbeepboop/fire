SPLIT: FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2-part1, FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2-part2

# FORMAL: the ret block's x30 frame carry is a named window lemma, not an inline simp (part 2 of 3 of the frame-carry split)

Part of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1.md`
(replanned 2026-12-10). Depends on part 1 of the split (the nested-merge walk planner
accepting the `_cont_K` shape again: the up-front `_none_br` refusal and the dead-taken
guard refusal in `_plan_nested_walk`, fixed in the commit that deleted the part-1 doc),
or `_emit_nested_conts` never runs.
Part 3 depends on this part.

## Goal

The `_emit_nested_conts` emitter (`formal/arm64_proof_gen.py`, def near L16292;
find by name) proves the ret block's `hfr_{R_bi}` frame carry with an inline
`simp (disch := omega) [UInt64.toNat_sub, UInt64.toNat_add, mem_read_after_write_u64, ...]`
(the `_ret_and_terminal` site, near L16375). Replace that one site with a
citation of a named, per-block window lemma, declared once per block.

The ret block is NOT net-zero in `sp` (its `qT0` moves `sp := sp + 131072`,
then each pair load is followed by `sp := +16`). The `{S}_mem_frame` lemma that
landed (`_gen_block_walk_lemmas`, the `frame_defs` branch, around L8298-8391)
only covers net-zero blocks and states `sp`, `sp+0`, `sp+8` reads. It cannot be
cited for the ret block, so this part adds the window statement the ret block
needs.

Frame facts measured on this tree (generation only, `bigbody` from
`test_formal_eval_eq_mojo_bridge.PROGRAMS`, 0.1 GB): 22 `{S}_mem_frame` lemmas
emitted, **0 of them cited anywhere** in the generated text. They cost bytes
and prove nothing until a site uses them. Part 3 must either cite them or
remove the unused ones; this part decides the window statement that the ret
block needs.

## Acceptance

- The ret block gets one `{S}_ret_frame` lemma (name may differ; one per
  ret block, declared once): for the entry state `st` and the ret block's exit
  state `E`: `E.sp` equals the sp the block's `qT0` sets, and
  `mem_read_u64 E.mem (st.sp + 131072 + 8*i)` equals the same read on `st.mem`
  for the ten offsets `i = 0..9` the ret block reads (x25/26, x23/24, x21/22,
  x19/20, x29/30). The offsets are taken from the block's words by the same
  evaluator `_reduced_sp_num` uses, not hard-coded literals. Verify the offsets
  against the generated text before stating them.
- The `_ret_and_terminal` site (`have hfr_{R_bi}`) cites that lemma. Its inline
  `simp (disch := omega)` at that site is gone. The address normalisation is
  done with `simp only` plus `u64_ofNat_add`, not with the full frame simp set.
- The `hx30` side condition and the `hjump_` derivation are unchanged; only the
  frame equality's proof changes.
- The seq2 Lean check still passes with the change (secondary, see Done when).

## Done when

New pin `TestBridgeSimpset.test_the_ret_block_frame_carry_is_named` in
`test_formal_eval_eq_mojo_bridge.py` (added in this part): for the `seq2`
fixture, the `_cont_` declaration that contains the ret block's `hfr_` has no
`simp (disch := omega) [UInt64.toNat_sub` text in its ret-block frame carry, and
cites a declared `*_ret_frame` lemma. Run:

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset.test_the_ret_block_frame_carry_is_named

Generation only (seconds, 0.2 GB). Red before (the inline simp is there), green
after. Secondary, not the gate: run the Lean check on the seq2 fixture under
the 8 GB memslot:

    python3 tools/memslot.py --gb 8 --label seq2 -- python3 test_formal_eval_eq_mojo_bridge.py TestTheNestedMergeWalkTypechecks

(about 85 s, ~4 GB, needs `ProofLib` built first with `python3 tools/suite.py -j1 prooflib`).
If this Lean check fails, the part is not done: do not weaken the pin.

## Notes

- Design evidence (from the earlier planning rounds, to re-check against the
  current text): the ret block's pairs sit at base+{0,16,32,48,64}, so the reads
  are `st.sp + 131072 + {0..72}`, and x30 is at base+72 = `st.sp + 131144`. An
  earlier draft said six words ending at +40; that was wrong, checked against
  the dump.
- The ret block's `qT0..qT6` make no memory writes, so `(qS6 E).x30` depends only
  on `E.sp` and the ten words of `E.mem`. That is why one window lemma suffices.
- The x30 address is a sum of the `+131072` and three `+16` steps in the
  unfolded goal. A syntactic rewrite will not fire on it; normalise first.
- Leave `_emit_cont_arm`'s arm frame sites alone here (part 3).

## Status

Planned 2026-12-10 (replan of the hard doc). No code change yet.
