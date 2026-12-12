# GATE run-budget part23-part7: convert the 11 run sites in test_gimple_runner.py

Part of `GATE_run_wall_budget_still_load_reachable-part23` (hard, replanned 2026-12-11).
Converts the run sites of this file and nothing else. Depends on nothing. `test_gimple_runner.py`
is in the `gimplerunner` job, which is not a claimed lane.

## Goal

The 11 run sites in `test_gimple_runner.py` go through `exec_budget.run_captured(...)`. Compile
and link budgets keep their wall budget. Only runs change.

## Acceptance

- `python3 exec_budget.py --check test_gimple_runner.py` exits 0.
- Every run that was `subprocess.run(..., timeout=RUN_TIMEOUT_S)` returns a `CompletedProcess`, so
  no assertion changes. The commit message names which runs were sized by measurement.
- The file's own test is run once with `python3 tools/memslot.py --gb 8 --label test_gimple_runner -- python3 test_gimple_runner.py`
  and its PASS/FAIL names match HEAD. The run output goes in the commit message.

## Done when

`python3 exec_budget.py --check test_gimple_runner.py` exits 0.
