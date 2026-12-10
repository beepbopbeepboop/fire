# FORMAL: two walk planners ship side by side; retire the disabled `_gen_wp_walk` (part 3 of 3)

Part of the split of `bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2.md`
(round 15's still-open consolidation item). Independent of parts 1-2.

## Goal

Leave one compositional-walk strategy in `formal/arm64_proof_gen.py`. Today
two strategies claim the same job: the live `_plan_terminal_walk` /
`_plan_nested_walk` chain (`_WALK_COMPOSITIONAL`, rounds 11-13) and the
disabled `_gen_wp_walk` (`_WP_MIN_PATHS = 10 ** 9`, unreachable by default).
The `_gen_wp_walk` measurements (2026-11-27 in the parent doc) show its
terminal value flow does not close at four or more `if`s (kernel excessive
memory / deep recursion) and it was never enabled; the `_plan_*_walk` chain
is the one the fixtures and `bigbody` actually use. Per `CLAUDE.md`
(consolidate duplicates, do not maintain parallel implementations), retire
the disabled planner.

## Acceptance

- No `_gen_wp_walk`, `_WP_MIN_PATHS`, `_wp_cond_text`, `_via_prog_default`,
  `_WP_MEM_LEMMAS`, or `_ARM64_STATE_FIELDS` remains in
  `formal/arm64_proof_gen.py` (grep clean), and the pre-pass dispatch in
  `_gen_universal_e2e_cfg` is gone: the walk dispatch is the `_plan_*_walk`
  chain, then the DFS.
- The `wp-walk-terminal` CFG leaf site is removed coherently: its emission,
  its registry entry in the generator's leaf-site table, and its
  `EXPECTED_CFG_LEAF_SITES` entry in `test_formal_call_proof_gen.py` go in
  the same commit, with that file's census assertions otherwise unweakened.
- Generation is byte-identical for `ifonly`, `elif3`, `condassign`, and
  `bigbody` before/after (the worker records the `cmp` result; round 15
  measured `_gen_wp_walk` is not reached for the four bridge fixtures).
- `lib/ProofLib.lean`'s `arm64_ite_*` lemmas are untouched in this part
  (library lemmas; whether they have other users is a separate question).

## Done when

New pin `TestBridgeSimpset.test_the_walk_has_one_planner_the_disabled_wp_walk_is_gone`
in `test_formal_eval_eq_mojo_bridge.py` (added in this part). Run:

    python3 test_formal_eval_eq_mojo_bridge.py TestBridgeSimpset.test_the_walk_has_one_planner_the_disabled_wp_walk_is_gone

Generation only (measured 0.3 GB / ~5 s for the bridge fixtures). It asserts
the retired symbols are absent from `formal.arm64_proof_gen` and that
`bigbody` still declares its `*_cont_*` chain. Red today (symbols present),
green after.

## Notes

- Boundaries measured on this tree (find by name; line numbers drift): the
  `_gen_wp_walk` section runs from `_WP_MIN_PATHS` to just before
  `_emit_trap_bl_closure`, which is shared with the DFS and must stay; the
  `_wp` pre-pass dispatch sits in `_gen_universal_e2e_cfg` before the walk
  planner block; the second dispatch comment ("The two walks, in the order
  they claim a shape") and the `wp-walk-terminal` emission sit near the end
  of `_gen_universal_e2e_cfg`.
- Secondary verification for the worker's report (not the Done-when):
  `test_formal_call_proof_gen.py`'s CFG-leaf census test class, plus the
  byte-identity `cmp` above. Corpus-wide proof-shape verdicts remain the
  integrator's `formal_sweep`.
