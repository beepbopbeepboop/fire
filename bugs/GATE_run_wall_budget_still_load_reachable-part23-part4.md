# GATE run-budget part23-part4: convert four single-site files, and retire their two numeric ratchet rows

Part of `GATE_run_wall_budget_still_load_reachable-part23` (hard, replanned 2026-12-11).
Converts the run sites of this batch and nothing else. Depends on nothing.

## Goal

Each file here has one or two run sites. Convert them to `exec_budget.run_captured(...)`,
and remove the two `STALE_PER_CHILD_BUDGETS` rows in `test_suite.py` whose files this part converts.

## Files (5 run sites)

- `test_regress_coroutine_field_list_pop.py` — 2 sites (wall `RUN_TIMEOUT_S`)
- `test_codegen_contextlib_aexit_asyncgen.py` — 1 site
- `test_gimple_class_import_cross_module.py` — 1 site (also a numeric `timeout=` row in `STALE_PER_CHILD_BUDGETS`)
- `test_gimple_module_global_pending_owner.py` — 1 site (also a numeric `timeout=` row in `STALE_PER_CHILD_BUDGETS`)

## Method

As in the landed part23-part3 conversion (the four regression pins; `test_budget_regression_pin.py` pins them): `subprocess.run(..., timeout=...)` becomes `exec_budget.run_captured(...)`
with a `CompletedProcess` return. For the two files with numeric rows, the literal goes
away with the call, so their rows in `STALE_PER_CHILD_BUDGETS` (`test_suite.py`) are dropped
in the same commit. Compile budgets stay as they are. Do not move any test's verdict.

## Acceptance

- `python3 exec_budget.py --check` on the four files exits 0.
- `test_suite.py`'s `STALE_PER_CHILD_BUDGETS` has no row for these two files. The residue
  census is already red on HEAD for reasons outside this part (`bugs/TEST_stale_per_child_budget_census_drift.md`);
  do not reconcile the rest of the table here, only drop these two rows.
- Each file's own run gives the same PASS/FAIL names as HEAD (recorded in the commit message).

## Done when

`python3 exec_budget.py --check test_regress_coroutine_field_list_pop.py test_codegen_contextlib_aexit_asyncgen.py test_gimple_class_import_cross_module.py test_gimple_module_global_pending_owner.py` exits 0.
