# CODEGEN: `save_func_state` / `restore_func_state` drop `_cur_bigint_params`

**Found:** 2026-12-09, running `test_gimple.py` on branch `work/bug-land-fix-rescue-compile-fail-tools-g` (the rescued `__int__` pin landed alongside it).

**Symptom:** `test_gimple.py` fails one case:

    FAIL  func_state_snapshot_covers_reset_func
          _reset_func resets gen._cur_bigint_params but save_func_state does not capture it
          _reset_func resets gen._cur_bigint_params but restore_func_state does not put it back

Result on that run: `484 passed, 1 failed`. The failure is identical on master (`emit_infra.py` is byte-identical to master's).

**Expected:** every field `_reset_func` resets is captured by `save_func_state` and restored by `restore_func_state` (the test's docstring explains why: a lambda is lifted through `_reset_func` mid-function, so the parent's state must survive it).

**Actual:** `_reset_func` (`mojo/backend_gimple/emit_infra.py:364-365`) sets `gen._cur_bigint_params`, but `save_func_state` (`emit_infra.py:1278`) and `restore_func_state` (`emit_infra.py:1418`) do not mention it. A lambda lifted inside a function that has bigint params therefore clobbers the parent's bigint-param set and does not restore it.

**Next step:** add a `fs_cur_bigint_params` field to `FuncState`, capture `gen._cur_bigint_params` in `save_func_state`, and restore it in `restore_func_state`. Then run `python3 tools/memslot.py --gb 8 --label t -- python3 test_gimple.py` and confirm `func_state_snapshot_covers_reset_func` passes. Add a regression test only if the existing one does not already pin the lambda-inside-bigint-parent case.
