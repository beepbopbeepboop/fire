#!/usr/bin/env python3
"""Regression test: `for <target> in <var>` over a variable holding a zip
wrapper, plus `next(<var>)` over the same variable.

Bug: bug:CODEGEN_zip_wrapper_for_over_var.  A variable holding the zip
wrapper's `__next__` returns a by-value synthesized `MojoTuple_*` struct
whose `_0`..`_N-1` fields are the tuple slots.  The struct-iter loop
declared the whole multi target as one variable of that struct type
(gcc: "expected ')' before ',' token"), the single-target path bound the
struct directly and printed it as a raw decimal word, and `next(x)`
returned the struct, so printing it took the same word-formatting path.
The loop now unpacks the struct's registered fields (multi target) or
materializes them into the marked pair list the direct `zip(...)` loop
binds (single target / `next(x)`), matching CPython.

Run:  python3 test_gimple_zip_wrapper_for_over_var.py
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_gimple_runner import compile_mojo_to_gimple_exe


def _run(src):
    exe = compile_mojo_to_gimple_exe(src)
    out = subprocess.run([exe], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, f"{src!r}: rc={out.returncode} err={out.stderr!r}"
    return out.stdout


CASES = [
    ("doc repro: multi target, module scope",
     "x = zip([1, 2], ['a', 'b'])\nfor i, v in x:\n    print(i, v)",
     "1 a\n2 b\n"),
    ("doc repro: single target, module scope",
     "x = zip([1, 2], ['a', 'b'])\nfor p in x:\n    print(p)",
     "(1, 'a')\n(2, 'b')\n"),
    ("doc repro: multi target, function scope",
     "def f():\n    x = zip([1, 2], ['a', 'b'])\n"
     "    for i, v in x:\n        print(i, v)\nf()",
     "1 a\n2 b\n"),
    ("doc repro: single target, function scope",
     "def f():\n    x = zip([1, 2], ['a', 'b'])\n"
     "    for p in x:\n        print(p)\nf()",
     "(1, 'a')\n(2, 'b')\n"),
    ("single target subscript matches direct zip loop",
     "x = zip([1, 2], ['a', 'b'])\nfor p in x:\n    print(p[0], p[1])",
     "1 a\n2 b\n"),
    ("module-global wrapper read inside a function",
     "x = zip([1, 2], ['a', 'b'])\ndef f():\n    for i, v in x:\n"
     "        print(i, v)\nf()",
     "1 a\n2 b\n"),
    ("next(variable) at module scope",
     "x = zip([1, 2], ['a', 'b'])\nprint(next(x))",
     "(1, 'a')\n"),
    ("next(variable) in function scope",
     "def f():\n    x = zip([1, 2], ['a', 'b'])\n"
     "    print(next(x))\nf()",
     "(1, 'a')\n"),
]


def test_zip_wrapper_for_over_var():
    for label, src, want in CASES:
        got = _run(src)
        assert got == want, f"{label}: {src!r} printed {got!r}, want {want!r}"


if __name__ == '__main__':
    test_zip_wrapper_for_over_var()
    print("PASS: zip wrapper over variable")
