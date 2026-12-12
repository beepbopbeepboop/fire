# GATE run-budget part23-part1: one shared helper for the per-file CPU-bound pins

Part of `GATE_run_wall_budget_still_load_reachable-part23` (hard, replanned 2026-12-11).
Converts no run sites. It adds the shared helper and moves the codegen pin files onto it.

## Goal

Every per-file pin that asserts "no wall `timeout=` in this file" currently
repeats the same three lines: open `__file__`, `ast.parse`, call
`exec_budget.wall_timeout_lines`. Replace that with one helper in
`exec_budget.py`, so the pins are one-liners and the walk lives in one place
(CLAUDE.md: consolidate duplicates).

Scope of this part: add the helper to `exec_budget.py`, and convert the pins in
files named `test_codegen_*.py` and `test_gimple_*.py` (the `_run_children_are_cpu_bounded`
variant in `test_gimple_async_runner.py` is in scope too). `part23-part2` converts the rest.

## Acceptance

- `exec_budget.py` has one public function, `wall_run_lines(path)`, returning
  the sorted line numbers from `wall_timeout_lines` for the parsed file at `path`.
  It is the only place that opens a file and calls `wall_timeout_lines` for a pin.
- Every `test_codegen_*.py` and `test_gimple_*.py` pin that had its own
  open/parse/walk now calls `wall_run_lines(__file__)`. The pin's assertion text
  and its verdict are unchanged.
- `python3 exec_budget.py --census --run-budget` is unchanged by this part (0 new
  or removed sites), since no run site is converted here.

## Done when

`python3 test_codegen_async_method_exc_args.py` exits 0 and prints the same
PASS line as HEAD, and `python3 exec_budget.py --check` on the same file exits 0
(AST walk only, no child process).
