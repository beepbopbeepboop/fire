#!/usr/bin/env python3
"""Regression for CODEGEN_ab_native_fails — match_stmt divergence.

This pins the remaining divergence down to the builtin "match_stmt"
case: when both paths (python fire.py --dump and compiled mojoc --dump)
produce byte-identical .ci files, the bug is fixed.

A missing `mojoc` is a FAILURE, not a skip: a skip here would report green
for a case that was never compared, which is exactly the silent pass this
test exists to prevent. Build the compiler first (`make mojoc`).

Usage: python3 test_ab_native_regression.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def test_regression_pins_match_stmt():
    """Only match_stmt diverged before fix; after fix it must be IDENTICAL.

    Runs test_ab_native.test_inline_source("match_stmt", ...) which
    compiles the same source through the python path and native (mojoc)
    path and compares .ci files byte-for-byte.
    """
    import test_ab_native

    if not os.path.exists(test_ab_native.MOJOC):
        raise AssertionError(
            f"FAIL: {test_ab_native.MOJOC} not found; the match_stmt parity "
            "check cannot run. Build it with `make mojoc`.")

    source = test_ab_native.BUILTIN_TESTS["match_stmt"]
    result = test_ab_native.test_inline_source("match_stmt", source)

    if not result:
        raise AssertionError(
            "FAIL: match_stmt diverged between python and native backends "
            "(the ab-native match_stmt parity regression; fixed on master by "
            "787ef5621 and 8e1ecaa44).")
    print("PASS: match_stmt .ci files are IDENTICAL (byte-parity).")


if __name__ == '__main__':
    test_regression_pins_match_stmt()
