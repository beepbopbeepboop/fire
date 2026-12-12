# GATE run-budget part23-part6: convert the two run sites in test_selfhost.py

Part of `GATE_run_wall_budget_still_load_reachable-part23` (hard, replanned 2026-12-11).
Converts the run sites of this file and nothing else. Depends on nothing. `test_selfhost.py`
is in the `selfhost` job, not a claimed lane.

## Goal

The two run sites in `test_selfhost.py` go through `exec_budget.run_captured(...)`. The
self-host build (`fire.build_executable(fire.py)`) keeps its compile budget. Only the run of
the produced executable changes.

## Acceptance

- `python3 exec_budget.py --check test_selfhost.py` exits 0.
- The file's header comment says which of the two sites is a compile and which is a run, and the
  run is CPU-bounded (`RUN_CPU_BUDGET_S` unless measured otherwise).
- The file's own test is NOT run here (it is a self-host build; the integrator runs it).

## Done when

`python3 exec_budget.py --check test_selfhost.py` exits 0.
