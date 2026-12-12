# GATE run-budget part23-part5: convert the formal-admitted, formal-value-model and formal-os-backing run sites

Part of `GATE_run_wall_budget_still_load_reachable-part23` (hard, replanned 2026-12-11).
Converts the run sites of this batch and nothing else. Depends on nothing. None of these three files
is held by a claimed lane (their suite jobs are `formal-admitted`, `formal-value-model`, `formal-os-backing`).

## Goal

Every child-process run in these three files goes through `exec_budget.run_captured(...)`.
Compile and link budgets keep their wall budget.

## Files (8 run sites)

- `test_formal_admitted.py` — 4 sites
- `test_formal_value_model.py` — 3 sites
- `test_formal_os_backing.py` — 1 site

## Method

As in the landed part23-part3 conversion. Measure each file's healthy worst-case run on an idle box before sizing
`cpu_s`; the 0.1 s rule decides whether `RUN_CPU_BUDGET_S` is enough. Do not raise the global
constant. Record the measurement in the file header.

## Acceptance

- `python3 exec_budget.py --check test_formal_admitted.py test_formal_value_model.py test_formal_os_backing.py` exits 0.
- Each file's own run (`python3 tools/memslot.py --gb 8 --label <file> -- python3 <file>`)
  gives the same PASS/FAIL names as HEAD. The formal runs may need `lean`: if one needs a heavy
  proof run, do not run it here; report that in the commit and leave its verdict to the integrator.

## Done when

`python3 exec_budget.py --check test_formal_admitted.py test_formal_value_model.py test_formal_os_backing.py` exits 0.
