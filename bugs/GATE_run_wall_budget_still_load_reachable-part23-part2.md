# GATE run-budget part23-part2: move the remaining per-file CPU-bound pins onto the shared helper

Part of `GATE_run_wall_budget_still_load_reachable-part23` (hard, replanned 2026-12-11).
Depends on `GATE_run_wall_budget_still_load_reachable-part23-part1` (the `wall_run_lines` helper).

## Goal

Finish the consolidation `part23-part1` started: every remaining pin that walks its
own file for a wall `timeout=` calls `exec_budget.wall_run_lines(__file__)` instead.
These are the pins named `test_every_run_is_cpu_bounded`, `_run_children_are_cpu_bounded`
and `check_every_run_is_cpu_bounded` in the `test_formal_*.py` and other non-codegen files.
There are about 40 such files; `grep -rln` for those three names finds them.

## Acceptance

- No file in the tree (outside `.tmp/`) keeps its own `ast.parse` + `wall_timeout_lines`
  walk for a CPU-bound pin. `grep -rn "wall_timeout_lines(ast.parse" --include=*.py .`
  lists only the helper itself.
- Each pin's assertion text and verdict are unchanged.
- `exec_budget.py --census --run-budget` reports the same sites as before this part.

## Done when

`test -z "$(grep -rln 'wall_timeout_lines(ast.parse' --include=*.py . | grep -v -e '^./exec_budget.py$' -e '^./.tmp/')"`
exits 0 (no file other than the helper walks its own source for a wall timeout).
Do NOT use `test_budget_regression_pin.py` as the test to prove this: it runs the whole
budget census, so an unrelated census red fails it too. (It now exits non-zero on a
red census, as `test_budget_regression_pin_selftest.py` pins; before the
bug-test-budget-regression-pin-passes-ov fix it printed PASS and exited 0 on a red
census.)
