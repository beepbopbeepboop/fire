#!/usr/bin/env python3
"""Pin for bugs/mid/CODEGEN_fnptr_spread_double_slot_crash.md.

A double element in a `*` spread through a lambda VALUE (`f(*[1.5, 2.5])`)
was refused at run time, and an untyped lambda cannot read a double argument
at all: its parameters are int64 words, so a double handed to it in an FP
register reads as 0. The non-spread `f(1.5, 2.5)` printed 0 for the same
reason. The pin compiles the program from the doc's `## Done when` section
through the link-mode driver and requires stdout identical to CPython's.
"""

import sys

from test_link_mode import _run_single_file_vs_cpython


SRC = (
    'def main():\n'
    '    f = lambda a, b: a * b\n'
    '    print(f(*[1.5, 2.5]))\n'
    '    g = lambda a, b: a + b\n'
    '    print(g(*[1, 2]))\n'
    '    print(g(*[1, 2.5]))\n'
    '    print(f(*[1.5, 2.5]) + 1.0)\n'
    '    print(f(1.5, 2.5))\n'
    'main()\n'
)

EXPECTED = '3.75\n3\n3.5\n4.75\n3.75\n'


def test_lambda_value_star_spread_with_double_elements() -> bool:
    """Done-when program from the bug doc: double and mixed-kind spreads
    through untyped lambdas, a double-returning spread, and the plain
    double-argument call, all against CPython."""
    rc, stdout, py_rc, py_stdout = _run_single_file_vs_cpython(
        'fnptrdbl', SRC, 'fnptr_dbl_')
    ok = rc == 0 and py_rc == 0 and stdout == py_stdout and stdout == EXPECTED
    if not ok:
        print(f"  ✗ lambda_value_star_spread_with_double_elements: "
              f"rc={rc} stdout={stdout!r} (CPython rc={py_rc} {py_stdout!r})")
    return ok


CASES = [
    test_lambda_value_star_spread_with_double_elements,
]


def main() -> int:
    passed = 0
    failed = 0
    for case in CASES:
        try:
            ok = case()
        except Exception as e:
            print(f"  ✗ {case.__name__} raised: {e}")
            ok = False
        if ok:
            passed += 1
        else:
            failed += 1
    print(f"Results: {passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
