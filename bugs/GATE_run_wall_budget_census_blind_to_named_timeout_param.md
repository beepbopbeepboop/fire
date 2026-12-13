# GATE run-budget census is blind to CPython runs under a `timeout=` parameter

Found while converting `test_gimple_runner.py` (part23-part7). `python3 exec_budget.py --check test_gimple_runner.py`
exits 0, yet the file still runs child processes under a wall clock:

- `test_gimple_runner.py` ~line 15968, `_compile_n_files_and_run`: `cp = subprocess.run([sys.executable, ep], ...,
  timeout=timeout, cwd=wd)`. `timeout` is a parameter; its callers pass `COMPILE_TIMEOUT_S`. This is a CPython
  reference run of the test program, i.e. a RUN, budgeted as a COMPILE, so the census (which exempts budgets by
  NAME) never sees it.
- `test_gimple_runner.py` ~line 16339, `_compile_cpython_checkout_and_run`: `cp = subprocess.run([sys.executable,
  entry], ..., timeout=timeout, env=cp_env)` with `timeout=120` as a literal default. Same blind spot, plus a literal.

`wall_timeout_sites` matches only bare or attribute names, so a `timeout=<parameter>` is never classified as a run
or a compile. The census answers "0 sites" for a file that still has wall-clock runs.

## Expected

Every CPython reference run of a test program goes through `exec_budget.run_captured` (CPU-bounded), like the
compiled-binary runs already do. The `timeout=120` literal goes away with it.

## Status
- 2026-12-12: checked on a clean export of master (`git archive master`). Part 1 is already done there:
  both CPython reference runs in `test_gimple_runner.py` (`_compile_n_files_and_run`, and
  `_compile_cpython_checkout_and_run`) go through `_run_bounded` (CPU-bounded). The two remaining
  `timeout=timeout` calls in those functions are the gcc compile budget and are correctly wall-clock.
  `exec_budget.py --check test_gimple_runner.py` exits 0 on master. Part 2 (census design) is still open:
  no pin covers a `timeout=<parameter>` on a `sys.executable` argv, and nothing on master tracks it.
  The branch that carried the test_gimple_runner.py conversion was dropped (its content duplicated master).

## Next step

1. In `test_gimple_runner.py`, convert the two CPython runs above to `run_captured([sys.executable, ...], cwd=..., env=...)`
   and keep the compile `subprocess.run` calls (they are compiles) on their wall budget.
2. Decide how `wall_timeout_sites` should treat a `timeout=<name>` whose name is a parameter. Either the census
   resolves the enclosing function's parameter default and callers, or a `timeout=` on a call whose argv starts with
   `sys.executable` is counted as a run. Pick one and add a `test_*.py` pin for it in `test_budget_regression_pin.py`.
3. Re-run `python3 exec_budget.py --census --run-budget --sites` and check the other converted files for the same shape.
