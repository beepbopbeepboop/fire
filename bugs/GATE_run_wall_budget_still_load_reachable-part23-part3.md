# GATE run-budget part23-part3: convert four regression pins' run sites to `run_captured`

Part of `GATE_run_wall_budget_still_load_reachable-part23` (hard, replanned 2026-12-11).
Converts the run sites of this batch and nothing else. Depends on nothing.

## Goal

Every child-process run in these four files goes through `exec_budget.run_captured(...)`,
so a run is bounded by its own CPU time and not by a wall clock the machine's load can reach.
Compile and link budgets (`COMPILE_TIMEOUT_S`, `LINK_TIMEOUT_S`) keep their wall budget.

## Files (8 run sites)

- `test_regress_codegen_async_with_untyped_manager_dispatch.py` — 2 sites
- `test_regress_codegen_contextlib_part3_attr_assign.py` — 2 sites
- `test_regress_codegen_contextlib_part5_p2_callable_local_call.py` — 2 sites
- `test_regress_codegen_coro_untyped_param_method_call.py` — 2 sites

## Method

Replace each `subprocess.run(..., timeout=RUN_TIMEOUT_S)` / `RUN_TIMEOUT` with
`exec_budget.run_captured(...)`, keeping the return a `CompletedProcess` so no assertion
changes. Use the default `RUN_CPU_BUDGET_S` unless the measured healthy worst case is above
0.1 s CPU; then size `cpu_s` at about 100x that and record the measurement in the file's header.
Do not raise the global constant. Do not change a red verdict; if a file was red on HEAD, record that in the commit message.

## Acceptance

- `python3 exec_budget.py --check test_regress_codegen_async_with_untyped_manager_dispatch.py test_regress_codegen_contextlib_part3_attr_assign.py test_regress_codegen_contextlib_part5_p2_callable_local_call.py test_regress_codegen_coro_untyped_param_method_call.py` exits 0.
- Each file's own run under `python3 tools/memslot.py --gb 8 --label <file> -- python3 <file>`
  gives the same PASS/FAIL names as HEAD. Both runs go in the commit message.

## Done when

`python3 exec_budget.py --check test_regress_codegen_async_with_untyped_manager_dispatch.py test_regress_codegen_contextlib_part3_attr_assign.py test_regress_codegen_contextlib_part5_p2_callable_local_call.py test_regress_codegen_coro_untyped_param_method_call.py` exits 0.
