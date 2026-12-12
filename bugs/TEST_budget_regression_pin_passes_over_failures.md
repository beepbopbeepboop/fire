# TEST: test_budget_regression_pin.py reports PASS while test_suite's budget checks FAIL

Found 2026-12-11 by replanning `GATE_run_wall_budget_still_load_reachable-part23`.

## What I ran and saw

    python3 test_budget_regression_pin.py ; echo rc=$?

printed the `FAIL budgets: ...` lines of `test_suite.py`'s residue census (census drift
from the AST walk, reconciled 2026-12-11), then `PASS budget_regression_pin`
and `rc=0`.

## Expected

A regression pin that exists to catch "reverting an exec_budget conversion" exits
non-zero when the check it runs fails. Here it does not.

## Why

`test_budget_regression_pin.py` does `from test_suite import test_no_stale_per_child_budget_is_left_as_a_literal`
and calls it bare, then prints `PASS budget_regression_pin` unconditionally. The
`check()` helper in `test_suite.py` prints FAIL and records the failure, but the
pin never reads that record, so its exit status is always 0.

## Exact next step

Make the pin reflect the check: either have `test_suite.py`'s budget test raise
(or return a status) that the pin turns into `sys.exit(1)`, or have the pin run
`test_suite.py`'s budget test through its failure counter. Then a red census makes
`python3 test_budget_regression_pin.py` exit non-zero, and the next budget
regression is seen. Add a self-test that feeds the pin a red census and requires
a non-zero exit.
