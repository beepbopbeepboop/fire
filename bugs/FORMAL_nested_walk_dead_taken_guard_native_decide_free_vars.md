# FORMAL: the nested walk's dead-taken guard proof `native_decide`s a goal with free variables (seq2 kernel witness red on master)

`TestTheNestedMergeWalkTypechecks` (the only kernel check of the nested-merge
walk, `test_formal_eval_eq_mojo_bridge.py`) fails on `master`. The generated
`seq2` proof is rejected by Lean in the guard chain's dead-taken arm. Nothing in
`tools/suite.py` runs this test, so the gate cannot see it.

## What happens

    python3 tools/memslot.py --gb 8 --label seq2 -- python3 test_formal_eval_eq_mojo_bridge.py TestTheNestedMergeWalkTypechecks

on `master` (snapshot of `3622fc18f`) and on `86b0bf2f4`: FAIL, `Lean rejected
the nested-merge walk`:

    seq2_proof.lean:5821:16: error: Expected type must not contain free variables   (master)
    seq2_proof.lean:5809:16: error: Expected type must not contain free variables   (86b0bf2f4)
      ¬(if 6 = 0 then
            decide
              (arm64_adds_flags
                ((if (st.sp - UInt64.ofNat 16).toNat = (st.sp - UInt64.ofNat 16 + 8).toNat then
                    UInt8.ofNat (st.x2.toNat % 256)  ...
                (bytes of (st.x20 + UInt64.ofNat 0)) ...))

The failing site is the `hguard_8` inside `seq2_cont_2`'s `by_cases hc_8`
taken arm. Its proof ends

    simp only [<block defs>, arm64_reg, ...]
    try simp (disch := decide) [mem_read_after_write_u64, ...]
    all_goals native_decide

and after the unfold the goal is `¬(arm64_matches_condition 6 s_8.nzcv = true)`
(cond 6 = VS) whose operand is the *loaded* pair the epilogue adds
(`mem_read_u64 … (st.sp - 16).toNat`, `st.x2`, `st.x20`). Those are free
variables of the cont's opaque entry state, so `native_decide` refuses and the
whole declaration (and the test) fails.

## What is expected

The test passes with 0 sorries. Round 13 measured it green on the same fixture
(`ok=True, 0 sorries, peak 3.9 GB, 90 s`, `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2.md`
Status 2026-12-09) and the family's parts 1/2/3 docs use it as the kernel
witness for the nested walk.

## Evidence / likely root

- The guard is the integer-overflow guard (`adds`/`b.vs`) of the epilogue's
  `x + y`; its operands are spilled and re-loaded, so the *entry state* does not
  fix them.
- `dead_taken` comes from `_overflow_guard_dead_taken`
  (`formal/arm64_proof_gen.py`, find by name; L11076 on `86b0bf2f4`) — a range
  fixpoint over the CFG's constant ranges. The *analysis* proves the taken edge impossible; the
  *proof* cannot, because `_emit_dead_arm(..., dead_taken=True)` (L16311 on `86b0bf2f4`)
  unfolds the block defs and `native_decide`s `¬cond` over the opaque entry
  state (free variables).
- The planner accepted this shape when the `_cont_K` chain was re-planned
  (`c42edd88e`, "plans its `_cont_K` chain again"): the docs say the
  "dead-taken guard refusal in `_plan_nested_walk`" was part of the pre-replan
  shape. So either the planner now admits a dead-taken guard it should refuse,
  or its operands became loads after a codegen change (the only compiler files
  that differ between `86b0bf2f4` and `3622fc18f` are
  `mojo/backend_gimple/cpp_core.py`, `emit_calls.py`, `mojo/middle/calls_shared.py`;
  the failure reproduces on both).
- `TestBridgeSimpset` is green on the same tree (21/21), so this is Lean-only:
  the text pins do not catch it.

## Next step

1. Confirm whether the guard was already dead-taken in the round-13 tree: build
   the `seq2` proof on a tree at/just before `c42edd88e` and diff the block-8
   `hguard` text against the current one. If the guard is the same and only the
   planner's admission changed, the refusal is the missing piece; if the
   operands became loads, the codegen change is.
2. Fix at the root: a dead-taken guard whose condition is not closed over the
   entry state must not be proved by `native_decide`. Either
   (a) have `_plan_nested_walk` refuse the shape (fall back to the DFS, which
   the pre-replan planner did), or
   (b) carry the range facts the analysis used into the proof and derive
   `¬cond` from them (a named lemma, not a `decide`).
3. Once green, register the test (or a generation+Lean pin for `seq2`) in
   `tools/suite.py`, or mark it `expect=` with this doc: an ungated kernel check
   is how this stayed red.
4. While red, the `seq2` Lean check named as the secondary verification in the
   ret-block frame-carry parts (part 1, commit `77621612a`; part 2,
   `bugs/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part2-part2.md`; part 3,
   `bugs/mid/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1-part3.md`) cannot
   serve as a witness for any of them; generation-only pins are the most those
   parts can claim until this is fixed.

## Status

Filed 2026-12-11 (lane `bug-formal-eval-eq-mojo-bridge-red-on-he-8`, found while
measuring the ret-block frame carry; not fixed here — the failing proof site is
the nested walk's guard chain, not the frame carry this lane owns).
