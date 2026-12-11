# FORMAL: emit a named `{S}_ret_frame` window lemma for the ret block (part 1 of 2 of the ret-block frame carry)

Part 1 of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2.md`
(replanned 2026-12-11). Part 2 (`...-part2-part1-part2-part2.md`) makes the `_ret_and_terminal`
site cite this lemma; this part only adds the declaration, so the generated text gains one
lemma and the site is unchanged.

## Goal

For the ret block (`R_bi` in `_gen_block_walk_lemmas`' caller, `formal/arm64_proof_gen.py`,
near L12899 and the nested emitter `_emit_nested_conts`, def near L16449), emit ONE theorem
`{S_R}_ret_frame`, declared once beside the block's `_adv`/`_eq`, stated generic in the entry
state `st`. It is the window fact the ret block needs and `{S}_mem_frame` (near L8395-8502,
net-zero blocks only) cannot state: the ret block moves `sp` (`qT0` sets `sp := sp + 131072`,
then each pair load is followed by `sp := +16`).

## Acceptance

- The generated `bigbody` text declares exactly one `theorem {S_R}_ret_frame (st : Arm64State)`
  (name may differ; one per ret block, no duplicates).
- Its statement: `E.sp` equals the sp that the block's `qT0` sets from `st` (`st.sp + 131072`
  after the prologue-free ret walk, as the block's words give it), AND
  `mem_read_u64 E.mem (st.sp + 131072 + 8*i) = mem_read_u64 st.mem (st.sp + 131072 + 8*i)` for
  each offset `i` in the set the ret block reads (ten words: x25/26, x23/24, x21/22, x19/20,
  x29/30, at byte offsets `{0,8,16,...,72}` from `st.sp + 131072`; x30 is at +72 = +131144).
  The offsets come from the block's words through the same evaluator `_reduced_sp_num` uses,
  not hard-coded literals. Check them against the generated text before stating them.
- The proof is the existing inline `simp (disch := omega) [UInt64.toNat_sub, UInt64.toNat_add,
  mem_read_after_write_u64, mem_read_after_write_u64_ne, mem_read_two_writes_same]` (plus the
  `simp only [unfold defs]` prefix) moved verbatim into the lemma body. Behaviour is unchanged:
  the `_ret_and_terminal` site still carries its inline simp in this part.
- The lemma is declared before the `_cont_` chain that uses it, so part 2 can cite it.

## Done when

New pin `TestBridgeSimpset.test_the_ret_block_declares_a_window_frame_lemma` in
`test_formal_eval_eq_mojo_bridge.py` (added in this part). For the `bigbody` text it asserts:
exactly one `theorem \w+_ret_frame (st : Arm64State)` is present, its body contains `.sp` and
`mem_read_u64` and the ten offsets `st.sp + 131072 + 8*i` for i in 0..9 (or the `+ 131144` x30
form), and it is declared exactly once. Run:

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset.test_the_ret_block_declares_a_window_frame_lemma

Generation only (seconds, 0.2 GB). Red before (no such lemma), green after.

Secondary, not the gate: `TestTheNestedMergeWalkTypechecks` must still pass, because the lemma
is new Lean text that must elaborate. Run it under the 8 GB memslot after `prooflib` is built
(`python3 tools/suite.py -j1 prooflib`):

    python3 tools/memslot.py --gb 8 --label ret-frame-p1 -- python3 test_formal_eval_eq_mojo_bridge.py TestTheNestedMergeWalkTypechecks

(about 85 s). If the lemma does not elaborate, the part is not done: fix the statement, do not
drop the pin.

## Notes

- Do not touch the `_ret_and_terminal` site in this part (that is part 2); the lemma is dead
  text until part 2 cites it, which is acceptable here because the window statement itself is
  what this part lands.
- The `{S}_mem_frame` lemmas that are never cited (22 measured) are part 3's concern, not this one.

## Status

Planned 2026-12-11 (replan of `...-part2-part1-part2`). No code change yet.
