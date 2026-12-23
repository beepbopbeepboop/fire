#!/usr/bin/env python3
"""Pin: doubles through a callable PARAMETER.

A lambda handed IN as a parameter (`def apply(g, x): return g(x)`) is not a
callee the call site inside `apply` can name, so the spread twin's
compile-time `_word_params` stamp never reached `g(*xs)`: the packed doubles
went to `mojo_dyn_call` as 'd' slots, which refused them ("a float argument
cannot be passed through a dynamic call to a function value that is not a
compiled generator"), and a double result travelling back out printed as its
box pointer decimal.

The fix is the record travelling with the VALUE: each lifted word-parameter
lambda's constructor registers its address
(`mojo_fnval_word_params_register`), and `mojo_dyn_call` boxes the packed 'd'
slots for a registered callee (`mojo_args_box_double_slots`) before its guard.
The pin is the bug doc's Done-when program: `apply` prints 5.0 and `spread`
prints 4.0, stdout identical to CPython's.
"""

import sys

from test_link_mode import _run_single_file_vs_cpython


SRC = (
    'def apply(g, x):\n'
    '    return g(x)\n'
    '\n'
    'def spread(g, xs):\n'
    '    return g(*xs)\n'
    '\n'
    'def main():\n'
    '    print(apply(lambda a: a * 2, 2.5))\n'
    '    print(spread(lambda a, b: a + b, [1.5, 2.5]))\n'
    'main()\n'
)

EXPECTED = '5.0\n4.0\n'


def test_callable_param_double_call_and_spread() -> bool:
    """Done-when program from the bug doc: a double through a callable
    parameter's plain call and through a `*` spread, against CPython."""
    rc, stdout, py_rc, py_stdout = _run_single_file_vs_cpython(
        'cpparamdbl', SRC, 'cpparam_dbl_')
    ok = rc == 0 and py_rc == 0 and stdout == py_stdout and stdout == EXPECTED
    if not ok:
        print(f"  ✗ callable_param_double_call_and_spread: "
              f"rc={rc} stdout={stdout!r} (CPython rc={py_rc} {py_stdout!r})")
    return ok


CASES = [
    test_callable_param_double_call_and_spread,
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