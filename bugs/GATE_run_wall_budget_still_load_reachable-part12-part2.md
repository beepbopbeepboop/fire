# GATE run-budget part12-part2: convert test_async_void_return and test_async_with_lock_guard to `run_captured`

Part of `GATE_run_wall_budget_still_load_reachable-part12` (hard, replanned 2026-12-11).
Converts the run sites of these two files and nothing else. The `--check` mode it
depends on (`exec_budget.py --check`, commit 543a3ba16) has already landed.

## Goal

Each file's child-process run is bounded by a wall clock. Move it to
`exec_budget.run_captured(...)`, so the run is bounded by its own CPU time
(`RUN_CPU_BUDGET_S`, 10 s), with the wall clock only as a backstop. Compile and link
calls keep `COMPILE_TIMEOUT_S`: a compile is a wall budget on purpose.

## Sites

- `test_async_void_return.py:132`: `subprocess.run([exe], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)`
- `test_async_with_lock_guard.py:193`: `_build_and_run(src, timeout=RUN_TIMEOUT_S)`, and the run
  is inside the helper at `test_async_with_lock_guard.py:125`:
  `subprocess.run([exe], capture_output=True, text=True, timeout=timeout)`.

The second site is the trap in this part. `--check` matches the NAME of the budget at the
call site (`RUN_TIMEOUT_S`), so it flags line 193 but not line 125, where the budget arrives
as the parameter `timeout`. Converting only line 193 would leave the real run on a wall
clock and turn the check green. Convert the helper's run at line 125 to `run_captured`, and
either drop the `timeout` parameter from `_build_and_run` or make the helper's default come
from the CPU budget. Do not keep a wall `timeout=` anywhere in the helper's run path.

## Method

1. `test_async_void_return.py`: replace the run at line 132 with `run_captured([exe], ...)`,
   keeping the `CompletedProcess` return shape.
2. `test_async_with_lock_guard.py`: convert the run inside `_build_and_run` (line 125) as above,
   then fix the caller at line 193. Keep `COMPILE_TIMEOUT_S` on the four compile calls
   (lines 100-116).
3. Drop `RUN_TIMEOUT_S` from the `exec_budget` import in each file only if nothing else in
   the file uses it (grep first).
4. Keep the default CPU budget. Only if the file's measured healthy run is above 0.1 s CPU,
   set `cpu_s` at about 100x that measurement, record it in the file header, and do not change
   the global constant.
5. If a file is red on HEAD, leave its verdict as it is and say so in the commit message.

## Acceptance

- `python3 exec_budget.py --check test_async_void_return.py test_async_with_lock_guard.py` exits 0.
- A grep for `timeout=` in `test_async_with_lock_guard.py` finds no run-path budget (compile
  calls keep `COMPILE_TIMEOUT_S`).
- Each file's own test runs and its PASS/FAIL names match HEAD's:
  `python3 tools/memslot.py --gb 8 --label test_async_void_return -- python3 test_async_void_return.py`
  `python3 tools/memslot.py --gb 8 --label test_async_with_lock_guard -- python3 test_async_with_lock_guard.py`
  Record both runs (HEAD and after) in the commit message.

## Done when

`python3 exec_budget.py --check test_async_void_return.py test_async_with_lock_guard.py` exits 0.
This is a static pin, cheap enough for the fast tier: it parses two files and runs no child process.

## Not in this part

Do not run `make check` or `make gate`. Do not touch compile budgets.
