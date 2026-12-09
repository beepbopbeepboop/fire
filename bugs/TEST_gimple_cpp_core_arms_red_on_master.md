# TEST: test_gimple_cpp_core_arms.py is red on master (16 failures, pre-existing)

**Status (2026-12-09):** open, not started. Found while verifying the
dict-key change in `mojo/backend_gimple/cpp_core.py`. The file is red on an
untouched `git archive HEAD`, so none of these 16 come from that change.

## What I ran

    python3 tools/memslot.py --gb 8 --label cpp-core-arms -- python3 test_gimple_cpp_core_arms.py

On HEAD (the test file as committed), it first crashes before reaching any
of its cases:

    AttributeError: '_IGen' object has no attribute '_async_api'

(`cpp_core._cpx_ident_expr` now reads `gen._async_api`; the test's `_IGen`
stub predates that.) Adding `self._async_api = None` to the stub is the only
fixture change made here, and it is in this commit. With it, the file runs to
completion and reports `30 arm(s) pinned across 5 printer(s), 16 failure(s)`.

## What the 16 failures are

They are not dict-key or generator behaviour. They fall into three groups:

1. **Ratchet on `_cpp_expr_ex` size** (2): `_cpp_expr_ex is 138 lines, over
   the 101-line ratchet` and `_cpp_expr_ex still has 34 movable line(s)`.
   The ratchet expects the new arm extracted with `tools/extract_arm.py`.
2. **Arm dispatch from `_cpp_stmt`** (9): `_cpp_stmt: not called from the
   parent: _cps_assign_stmt, _cps_aug_assign, ...`, and each `_cps_*` arm
   "called 0 times from _cpp_stmt". The stub harness does not route through
   `_cpp_stmt`, or the arms were moved and the test still calls them by the
   old path.
3. **Stale IR-helper text expectations** (4): e.g. `got '(int64_t)0', want
   'y'`, `got '((S *)(intptr_t)(self))->f', want 'self->f'`, and two `_W`
   struct-body strings that differ by one `operator` line.

## Exact next step

1. Run the file, read each FAIL, and decide per group whether the code or
   the expectation is the stale side. Do not weaken a case to make it pass.
2. Group 1: do the `tools/extract_arm.py` extraction the ratchet asks for, or
   raise the ratchet only with a reason written in the test.
3. Group 2: find where `_cpp_stmt` now dispatches (`cpp_core.py`) and make
   the stub drive that same path.
4. Group 3: re-check each `want` string against current output. Update it
   only where the new output is the intended one.

Quick test: `python3 test_gimple_cpp_core_arms.py` ends with `0 failure(s)`.
