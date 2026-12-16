#!/usr/bin/env python3
"""A function returning `next(<bool list iterator>)` keeps the `_Bool` kind.

The return-type inference pass decides a function's C return type from the
`_quick_type` estimate of each `return` expression, and the estimate had no
row for `next()` over a list-iterator cursor: `def g(): it = iter([False,
True]); return next(it)` declared `int64_t g(void)`, the `_Bool` element was
widened to 0/1 through the return slot, and the caller printed `0` for
`False` (the direct `x = next(it)` assignment was already correct via
`_bool_valued`, and a `-> Bool` annotation bypasses the estimate). The
estimate now answers the cursor's element value type -- `itcursor.slot_ctype`
of the list's element type, the same mapping the lowering
(`_lower_next_iter_cursor`) uses -- for both the `it = iter(<list>)` binding
shape and the direct `next(iter(<list>))` call shape. The same row carries
the float element through untruncated (`next()` over an `iter([1.5, ...])`
cursor used to come back as the integer 1).

Run:  python3 test_gimple_next_bool_function_return_kind.py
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


# (label, source, exact stdout) -- the doc's two repros first, then the
# neighbouring shapes: the named-list binding, the second element, the
# 2-argument form, and the guards (int elements, an annotation, a float and
# a string list) that must not regress.
CASES = [
    ("doc repro: return next(it) over a bool cursor",
     "def g():\n    it = iter([False, True])\n    return next(it)\n"
     "def f():\n    x = g()\n    print(x)\nf()",
     "False\n"),
    ("doc repro: return next(iter([False, True]))",
     "def g():\n    return next(iter([False, True]))\n"
     "def f():\n    x = g()\n    print(x)\nf()",
     "False\n"),
    ("second element of the bool cursor",
     "def g():\n    it = iter([False, True])\n    next(it)\n    return next(it)\n"
     "def f():\n    x = g()\n    print(x)\nf()",
     "True\n"),
    ("return next(it) over a named bool list",
     "def g():\n    xs = [False, True]\n    it = iter(xs)\n    return next(it)\n"
     "def f():\n    x = g()\n    print(x)\nf()",
     "False\n"),
    ("two-argument next(it, default) over a bool cursor",
     "def g():\n    it = iter([False, True])\n    return next(it, True)\n"
     "def f():\n    x = g()\n    print(x)\nf()",
     "False\n"),
    ("int elements unchanged",
     "def g():\n    it = iter([1, 2])\n    return next(it)\n"
     "def f():\n    x = g()\n    print(x)\nf()",
     "1\n"),
    ("-> Bool annotation still fine",
     "def g() -> Bool:\n    it = iter([False, True])\n    return next(it)\n"
     "def f():\n    x = g()\n    print(x)\nf()",
     "False\n"),
    ("float elements come back untruncated",
     "def g():\n    it = iter([1.5, 2.5])\n    return next(it)\n"
     "def f():\n    x = g()\n    print(x)\nf()",
     "1.5\n"),
    ("string elements still print",
     "def g():\n    it = iter([\"a\", \"b\"])\n    return next(it)\n"
     "def f():\n    x = g()\n    print(x)\nf()",
     "a\n"),
]


def test_next_bool_function_return_kind_cases():
    for label, src, want in CASES:
        got = _run(src)
        assert got == want, f"{label}: {src!r} printed {got!r}, want {want!r}"


if __name__ == '__main__':
    test_next_bool_function_return_kind_cases()
    print("PASS: next() bool function return kind")
