# GATE run-budget part23-part8: convert the 61 run sites in test_gimple.py

Part of `GATE_run_wall_budget_still_load_reachable-part23` (hard, replanned 2026-12-11).
Converts the run sites of this file and nothing else. Depends on nothing. `test_gimple.py`
is in the `gimple` job, not a claimed lane.

## Goal

The 61 run sites in `test_gimple.py` go through `exec_budget.run_captured(...)`. The file mixes
a 300 s `fire.py build` with a 30 s run of the executable it produced (see
`test_suite.py`'s `STALE_PER_CHILD_BUDGETS` comment). A build stays a compile budget. Only
the run changes. Sites whose right answer is none of these (a SIGTERM drain window, a host
tool probe) are named at the site and left as they are, with a comment.

## Acceptance

- `python3 exec_budget.py --check test_gimple.py` exits 0.
- Each converted run returns a `CompletedProcess`, so no assertion changes.
- `test_gimple.py`'s `STALE_PER_CHILD_BUDGETS` row (if any) is updated to the walk's count.
- The file's own test is run once under `python3 tools/memslot.py --gb 8 --label test_gimple -- python3 test_gimple.py`
  and its PASS/FAIL names match HEAD. Output goes in the commit message.

## Done when

`python3 exec_budget.py --check test_gimple.py` exits 0.
