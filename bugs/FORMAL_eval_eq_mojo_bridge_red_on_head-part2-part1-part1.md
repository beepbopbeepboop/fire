# FORMAL: the nested-merge walk stops planning its `_cont_K` chain (part 1 of 3 of the frame-carry split)

Part of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part1.md`
(replanned 2026-12-10). Depends on nothing. Parts 2 and 3 depend on this part:
the frame-carry sites live inside the `_cont_K` declarations, so while the
walk declines the nested shape there are no sites to name.

## Goal

Make `formal/arm64_proof_gen.py::_plan_nested_walk` accept the nested-merge
shape again, so the `seq2` fixture (two sequential `if`s over a parameter,
`TestBridgeSimpset.test_the_nested_merge_walk_shares_one_continuation_chain`)
emits its shared `seq2_cont_2` / `seq2_cont_1` lemmas, and `bigbody` declares
its `bigbody_cont_` chain again.

Measured on this tree (generation only, `python3 tools/memslot.py --gb 8 --label
simpset -- python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset`):
21 tests, 3 failures, all three the same regression:

- `test_the_nested_merge_walk_shares_one_continuation_chain`: `'seq2_cont_2'
  not found in {}: the nested shape did not plan the shared walk`
- `test_the_universal_proof_walks_blocks_once_not_per_leaf` (program `bigbody`):
  `bigbody: hcond_5 is emitted 2 times, once per CFG path through block 5`
- `test_the_walk_has_one_planner_the_disabled_wp_walk_is_gone`: `bigbody no
  longer declares its _cont_ chain`

So the DFS fallback is emitting the proof: `_plan_nested_walk` returns None
for both shapes. Nothing else in `bugs/` tracks this.

## Acceptance

- `_plan_nested_walk` returns a plan for the `seq2` nested-merge fixture, and
  the emitted text declares `seq2_cont_2` and `seq2_cont_1`, deepest first.
- `bigbody` declares `bigbody_cont_` lemmas again, and `hcond_5` is emitted
  once (the per-path duplication is gone).
- The refusal that fires is identified and recorded in this doc's Status: which
  `return None` in `_plan_nested_walk` (or in a helper it calls, e.g.
  `_is_branch`, `_walk_lane_ok`, the `bl`-block scan) declines each fixture. The
  fix must make the guard accept the shape the design covers, not weaken the
  pins and not special-case the fixture name.
- Shapes the design declines (loops, calls, contracts, short-circuit branches,
  range-loop heads, svc assumptions, multi-arg entries) still fall back to the
  DFS. That scope is unchanged.

## Done when

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset.test_the_nested_merge_walk_shares_one_continuation_chain

Generation only (a few seconds, 0.2 GB). Red on this tree, green after. The
other two `TestBridgeSimpset` failures above should also clear; re-run the whole
class and record the result, but the named test is the one that gates this part.

## Notes

- Start from the guard list in `_plan_nested_walk` (around `formal/arm64_proof_gen.py`
  L15735; find by name, line numbers drift). Instrument one `return None` at a
  time in a scratch copy under `.tmp/`, not in the tree, to find which guard
  fires for `seq2`. The `_is_branch` cut on `_var_regs` / `_param_reg` is the
  first suspect: it refuses any condition that reads a non-parameter variable.
- Do NOT run the Lean `seq2` check here; that is part 2's secondary check.
- Do not touch `_emit_nested_conts`' frame simps in this part; part 2 and part 3
  own them.

## Status

Planned 2026-12-10 (replan of the hard doc). No code change yet.
