# GATE run-budget part23-part10: register the tree-wide run-budget pin in the `check` bucket and retire the empty census

Part of `GATE_run_wall_budget_still_load_reachable-part23` (hard, replanned 2026-12-11).
Depends on `part23-part2` through `part23-part9`: every run site must already be converted
before this part can make the pin pass. This is the one part that adds a `tools/suite.py` registration.
Also depends on `bugs/TEST_stale_per_child_budget_census_drift.md` being fixed first: the
`budgets:` section of `test_suite.py` is red on HEAD, so the Done-when below cannot pass until
the census is reconciled. Do that reconciliation first, in its own commit, or this part stays red.

## Goal

Once the census reads `0 wall ...`, the run-budget pin is a registered job in the `check`
bucket, so a new wall-clock run site fails the everyday gate. Also remove the numeric
`STALE_PER_CHILD_BUDGETS` rows that are now converted.

## Acceptance

- `python3 exec_budget.py --census --run-budget` prints `0 wall `timeout=` site(s) in 0 file(s)`.
- `tools/suite.py` registers one job, `exec-budget-check`, that runs
  `python3 exec_budget.py --check` over every `test_*.py` and `tools/*.py`, and it is in the `check` bucket.
- `test_suite.py`'s `STALE_PER_CHILD_BUDGETS` has no row for a file that is now converted.

## Done when

`python3 test_suite.py` exits 0. (It contains the `budgets:` checks for the census, the
residue, and the STALE ratchet. Do not run `make check` or `make gate`.)
