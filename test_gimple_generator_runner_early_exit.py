"""Pins that test_gimple_generator_runner.run_tests() does not exit mid-run.

Regression for the early-exit that hid the tail of this runner: a red run
reported `524 passed, 1 failed` for a 535-case file, the last 8 never ran.
`run_tests()` used to carry `if _FAIL: ...; raise SystemExit(1)` checkpoints
between its cases. Any earlier failure therefore stopped the run before the
tail cases executed, and the red tally (`524 passed, 1 failed`) read like a
complete run. The fix drops the mid-run checkpoints, so every case reports and
the exit status is decided once, by the file's `__main__` block.

The test seeds a red tally (`_FAIL = 1`, as an earlier failure would leave it)
and requires that run_tests() (a) does not raise SystemExit and (b) reaches
the final tail call, `_test_method_returns_generator_via_subclass_inchain`.
Before the fix, (a) fails at the first checkpoint, so the tail never runs.
"""
import sys

import test_gimple_generator_runner as R


def main() -> int:
    failures = []
    reached_tail = []

    real_tail = R._test_method_returns_generator_via_subclass_inchain

    def recording_tail():
        reached_tail.append(True)
        real_tail()

    R._FAIL = 1  # an earlier failure in the run
    R._test_method_returns_generator_via_subclass_inchain = recording_tail
    try:
        R.run_tests()
    except SystemExit as e:
        failures.append(f"run_tests() exited mid-run (code {e.code}) "
                        "while the tally was red")
    finally:
        R._test_method_returns_generator_via_subclass_inchain = real_tail

    if not reached_tail:
        failures.append("the tail cases never ran (run_tests() stopped early)")

    for f in failures:
        print(f"FAIL  {f}")
    if failures:
        print(f"{len(failures)} failure(s)")
        return 1
    print("PASS  run_tests() reaches the tail with a red tally")
    return 0


if __name__ == '__main__':
    sys.exit(main())
