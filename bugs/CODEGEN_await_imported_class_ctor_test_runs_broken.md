# CODEGEN: test_await_imported_class_ctor.py cannot run — `R.RUN_TIMEOUT_S` was removed from test_gimple_async_runner (and the test is in no suite bucket)

## What I ran (2026-12-11, merged contextlib part5-part7 tree)

    python3 tools/memslot.py --gb 8 --label await-imported-class-ctor -- \
        python3 test_await_imported_class_ctor.py

## What I saw

    FAIL  imported AsyncExitStack constructed in coroutine body: module
    'test_gimple_async_runner' has no attribute 'RUN_TIMEOUT_S'
    0 passed, 1 failed        (child exit 1)

The test dies with an `AttributeError` before it exercises any codegen.

## What I expected

The test runs and passes: it is the only end-to-end coverage of the contextlib
host-shim cross-TU path (`AsyncExitStack` imported from `contextlib`,
`async with` in the root coroutine awaited through the shim's extern "C"
`_start` + DynAwaiter, callback argument kinds crossing shim -> nested `_run`
-> root closure). That path is HEALTHY on this tree — verified with a scratch
shim (`.tmp/verify_await_imported_scratch.py`, set `R.RUN_TIMEOUT_S = 120` on
the imported module, no tracked file edited): `PASS imported AsyncExitStack
constructed in coroutine body`, 1 passed, peak 0.2 GB. So the defect is
purely the test harness, not the codegen it covers.

## Root cause (measured)

- `test_await_imported_class_ctor.py` (written 243b6ab35, "contextlib host
  shim + cross-TU dyn await ... part1") runs its built image with
  `subprocess.run([exe], ..., timeout=R.RUN_TIMEOUT_S)` (line ~112), where `R`
  is `test_gimple_async_runner`.
- `c091aaffa` (2026-12-10, "gate: gimple-async-runner runs are CPU-bounded,
  not wall-clocked", pin for
  `GATE_run_wall_budget_still_load_reachable.md`) changed
  test_gimple_async_runner.py's import from
  `from exec_budget import COMPILE_TIMEOUT_S, RUN_TIMEOUT_S` to
  `from exec_budget import COMPILE_TIMEOUT_S, run_program`. Every `R.*`
  consumer that used `RUN_TIMEOUT_S` broke; this is the one that still does.
- The breakage is invisible to every gate because the test is registered in
  NO bucket of `tools/suite.py` (grep: no hit) — nothing ever ran it.
- The naive fix (re-export `RUN_TIMEOUT_S` from test_gimple_async_runner.py)
  goes against that file's own pin `_run_children_are_cpu_bounded`: a run
  child bounded by a wall `timeout=` is exactly what that pin forbids ("use
  exec_budget.run_program"). The pin only scans its OWN file for `ast.Name`
  spellings, so it does not catch this file's `R.RUN_TIMEOUT_S` attribute
  spelling; the tree-wide census does: `python3 exec_budget.py --census
  --run-budget` lists `test_await_imported_class_ctor.py  1`.

## Next step (exact)

1. Convert the run site (line ~112, `subprocess.run([exe], ...,
   timeout=R.RUN_TIMEOUT_S)`) to `exec_budget.run_captured` (or
   `run_program`) at the default `RUN_CPU_BUDGET_S`, following the
   established conversion pattern — `GATE_run_wall_budget_still_load_reachable.md`
   rounds ten/eleven converted `test_formal_sweep.py`
   and `test_star_reexport_resolution.py` the same way. Keep `COMPILE_TIMEOUT_S`
   on the gcc/g++ compiles (they are not runs). This retires the file's
   census row AND the AttributeError in one edit.
2. Verify: `python3 tools/memslot.py --gb 8 --label x -- python3
   test_await_imported_class_ctor.py` exits 0, prints
   `PASS  imported AsyncExitStack constructed in coroutine body`. (The
   codegen side is already proven by the scratch run above.)
3. Coordination: the run-site conversion belongs to the wall-budget lane
   (claim `bug:GATE_run_wall_budget_still_load_reachable`, its census lists
   this file among the 365 open sites) — pick it up there or claim it here,
   but do not let the two docs drift into duplicate work.
4. Optional, suite owner's call: registering the test in a bucket would give
   the host-shim cross-TU path executable coverage in `check`; registration
   is a `tools/suite.py` decision, not part of this fix.

Found while landing `work/bug-codegen-contextlib-exit-wrapper-capt-5`
(contextlib part5-part7): this test cites the then-open parent bug doc, whose
citation I rewrote when the chain closed. Pre-existing on master, unrelated
to that merge.