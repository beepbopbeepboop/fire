# GATE run-budget: residue census has no row for `test_runtime_fp16_param_x86_64.py`

Found 2026-12-11 while re-landing `GATE_run_wall_budget_still_load_reachable-part23-part7`
(`test_gimple_runner.py`'s runs). Not part of that conversion: the file and
the red are both newer than it, and the only reason this branch sees it is
that it merged today's master.

## What I ran and saw

    python3 tools/memslot.py --gb 8 --label pin -- python3 test_budget_regression_pin.py

    FAIL  budgets: the residue census is the residue: the census and the walk disagree.
          Converted a file? drop its row. Added a literal? add the file with its count
          and read its call sites. Difference: test_runtime_fp16_param_x86_64.py:
          census 0 vs walk 1 | census-only:
    FAIL  budgets: the residue is not allowed to GROW: 104 files carry a literal
          against a census of 103

`python3 test_suite.py` (the registered `suite-self-test` job) calls
`test_no_stale_per_child_budget_is_left_as_a_literal`, so this is a red in the
`check` bucket on master `64b41c069`, not only in the manual pin.

## Why

`test_runtime_fp16_param_x86_64.py` (landed with the `__fp16` x86_64 runtime
fix) spells a per-child COMPILE budget as a literal at its clang helper:

    test_runtime_fp16_param_x86_64.py:56:
        return subprocess.run([_CLANG, "-arch", "x86_64", *args],
                              capture_output=True, text=True, timeout=600, **kw)

That is a cold `clang -arch x86_64 -c runtime/fire_runtime.c`, i.e. a compile,
so the shared budget is `exec_budget.COMPILE_TIMEOUT_S` (the rule every
part23 batch follows), not a bare `600` and not a census row.

## Expected

- `python3 test_budget_regression_pin.py`'s two `budgets:` lines are PASS.
- The x86_64 cross-compile keeps a WALL budget (a compile stays on
  `subprocess.run`/`COMPILE_TIMEOUT_S`; only runs move to `run_captured`),
  sized from the call site rather than copied from another file.

## Exact next step

1. In `test_runtime_fp16_param_x86_64.py`, `from exec_budget import
   COMPILE_TIMEOUT_S` and pass `timeout=COMPILE_TIMEOUT_S`. If the cold
   cross-compile genuinely needs more than that, measure it and add a named
   constant with the measurement beside it — never a bare number.
2. Re-run `python3 test_budget_regression_pin.py` (under
   `tools/memslot.py --gb 8`) and require the two `budgets:` lines to be PASS.
3. Delete this doc in that commit.

Note: `test_runtime_fp16_param_x86_64.py` belongs to the x86 runtime/examples
area (the gate-x86-examples bug that filed it is closed); check
`python3 tools/control.py claims` before editing if that lane is live again.
Separately, the pin printing PASS despite these FAIL lines was a different bug
(the pin's exit status); it is fixed and landed (pinned by
`test_budget_regression_pin_selftest.py`), so this census red is now fatal to
`test_budget_regression_pin.py` until the fp16 literal above is converted.
That conversion is this doc's step 1 and remains open.
