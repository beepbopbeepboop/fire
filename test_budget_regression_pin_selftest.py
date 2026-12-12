#!/usr/bin/env python3
"""Self-test for test_budget_regression_pin.py: the pin must exit non-zero
when the budget census it runs is red, and 0 when it is green.

Before the fix the pin called `test_suite`'s budget check bare and then
printed PASS unconditionally: `test_suite.check()` records a failure in
`test_suite.FAILURES` and returns None, so a red census exited 0
(bug-test-budget-regression-pin-passes-ov, landed via
bug-land-test-budget-regression-pin-pass)."""
import sys, os, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_suite
import test_budget_regression_pin as pin


def _red_census():
    # The same call `test_no_stale_per_child_budget_is_left_as_a_literal` makes
    # when a check fails: check() prints FAIL and records it, returns None.
    test_suite.check('self-test: synthetic red census', False, 'synthetic')


def _green_census():
    test_suite.check('self-test: synthetic green census', True)


def _run_pin_on(budget_check):
    """Run the pin's main on one synthetic census, then remove what it
    recorded so this process's FAILURES list is left as it was found."""
    saved = len(test_suite.FAILURES)
    try:
        return pin.main(budget_check=budget_check, check_exec_budget=False)
    finally:
        del test_suite.FAILURES[saved:]


def test_red_census_makes_the_pin_exit_nonzero():
    rc = _run_pin_on(_red_census)
    assert rc != 0, f'pin exited {rc} on a red census'


def test_green_census_makes_the_pin_exit_zero():
    rc = _run_pin_on(_green_census)
    assert rc == 0, f'pin exited {rc} on a green census'


def test_red_exec_budget_census_makes_the_pin_fail():
    # The other half of the pin: `exec_budget --check` over the converted
    # files. A file that passes a run budget as a wall `timeout=` (a reverted
    # conversion) must make that half report failure, or the pin passes over it.
    with tempfile.TemporaryDirectory(prefix='pin_selftest_',
                                     dir=os.environ.get('TMPDIR')) as tmp:
        red = os.path.join(tmp, 'test_reverted_conversion.py')
        with open(red, 'w') as f:
            f.write('import subprocess\n'
                    'subprocess.run(["true"], timeout=RUN_TIMEOUT_S)\n')
        status = pin.exec_budget_status([red])
    assert status != 0, f'exec_budget_status exited {status} on a wall-timeout file'


def test_clean_exec_budget_census_is_not_a_failure():
    with tempfile.TemporaryDirectory(prefix='pin_selftest_',
                                     dir=os.environ.get('TMPDIR')) as tmp:
        clean = os.path.join(tmp, 'test_converted.py')
        with open(clean, 'w') as f:
            f.write('import subprocess\n'
                    'subprocess.run(["true"])\n')
        status = pin.exec_budget_status([clean])
    assert status == 0, f'exec_budget_status exited {status} on a file with no run budget'


if __name__ == '__main__':
    failed = 0
    for name, fn in [(n, f) for n, f in sorted(globals().items())
                     if n.startswith('test_') and callable(f)]:
        try:
            fn()
            print(f'PASS  {name}')
        except AssertionError as e:
            failed += 1
            print(f'FAIL  {name}: {e}')
    print('PASS budget_regression_pin_selftest' if not failed
          else f'FAIL budget_regression_pin_selftest: {failed} failed')
    sys.exit(1 if failed else 0)
