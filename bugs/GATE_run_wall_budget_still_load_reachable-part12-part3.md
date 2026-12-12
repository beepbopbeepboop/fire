# GATE run-budget part12-part3: convert test_closure_capture_comptime_func_params and test_codegen_async_instance_dunder_call to `run_captured`

Part of `GATE_run_wall_budget_still_load_reachable-part12` (hard, replanned 2026-12-11).
Converts the run sites of these two files and nothing else. The `--check` mode it
depends on (`exec_budget.py --check`, commit 543a3ba16) has already landed.

## Goal

The one run site in each file is a child-process run bounded by a wall clock
(`timeout=RUN_TIMEOUT_S`). Move it to `exec_budget.run_captured(...)`, so the run is bounded
by its own CPU time (`RUN_CPU_BUDGET_S`, 10 s), with the wall clock only as a backstop.
The `gcc -fsyntax-only` compile in `test_closure_capture_comptime_func_params.py` keeps
`COMPILE_TIMEOUT_S`.

## Sites

- `test_closure_capture_comptime_func_params.py:61`: `subprocess.run([exe], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)`
- `test_codegen_async_instance_dunder_call.py:108`: `subprocess.run([exe], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)`

## Method

1. In each file, replace the run call with `run_captured([exe], ...)` (import it from
   `exec_budget`), keeping the `CompletedProcess` return shape so no assertion changes.
2. Drop `RUN_TIMEOUT_S` from the `exec_budget` import in each file only if nothing else in
   the file uses it (grep first). `test_closure_capture_comptime_func_params.py` still needs
   `COMPILE_TIMEOUT_S`.
3. Keep the default CPU budget. Only if the file's measured healthy run is above 0.1 s CPU,
   set `cpu_s` at about 100x that measurement, record it in the file header, and do not change
   the global constant.
4. If a file is red on HEAD, leave its verdict as it is and say so in the commit message.

## Acceptance

- `python3 exec_budget.py --check test_closure_capture_comptime_func_params.py test_codegen_async_instance_dunder_call.py` exits 0.
- Each file's own test runs and its PASS/FAIL names match HEAD's:
  `python3 tools/memslot.py --gb 8 --label test_closure_capture_comptime_func_params -- python3 test_closure_capture_comptime_func_params.py`
  `python3 tools/memslot.py --gb 8 --label test_codegen_async_instance_dunder_call -- python3 test_codegen_async_instance_dunder_call.py`
  Record both runs (HEAD and after) in the commit message.

## Done when

`python3 exec_budget.py --check test_closure_capture_comptime_func_params.py test_codegen_async_instance_dunder_call.py` exits 0.
This is a static pin, cheap enough for the fast tier: it parses two files and runs no child process.

## Not in this part

Do not run `make check` or `make gate`. Do not touch compile budgets.
