#!/usr/bin/env python3
"""Bool elements of a list iterator keep their bool kind through `list`/`next`.

`print(list(iter([False, True])))` printed `[0, 1]` (the in-TU wrapper
materializer appended the `_Bool` result through the raw int append and
recorded the materialized list as int), and `print(next(it))` on a bool
list iterator printed `0`/`1` (the cursor's slot type dropped `_Bool` to
`int64_t`). Assigned `x = next(it)` also lost the bool spelling, and a
for-loop/comprehension over the cursor took the widened int word.

Run:  python3 test_gimple_iter_bool_elements_kind.py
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
    ("list(iter(literal))",
     "print(list(iter([False, True])))",
     "[False, True]\n"),
    ("list(iter(literal)) three elements",
     "print(list(iter([True, False, True])))",
     "[True, False, True]\n"),
    ("print(iter(literal)) materializes",
     "print(iter([False, True]))",
     "[False, True]\n"),
    ("next(it) twice",
     "def f():\n    it = iter([False, True])\n"
     "    print(next(it))\n    print(next(it))\nf()",
     "False\nTrue\n"),
    ("next(it) over a named bool list",
     "def f():\n    xs = [False, True]\n    it = iter(xs)\n"
     "    print(next(it))\nf()",
     "False\n"),
    ("assigned next(it) keeps bool",
     "def f():\n    it = iter([False, True])\n"
     "    x = next(it)\n    print(x)\nf()",
     "False\n"),
    ("for over bool iterator",
     "def f():\n    it = iter([True, False])\n"
     "    for x in it:\n        print(x)\nf()",
     "True\nFalse\n"),
    ("comprehension over bool iterator",
     "def f():\n    it = iter([False, True])\n"
     "    print([x for x in it])\nf()",
     "[False, True]\n"),
    ("list(it) after next(it)",
     "def f():\n    it = iter([False, True])\n"
     "    print(next(it))\n    print(list(it))\nf()",
     "False\n[True]\n"),
    ("int lists unchanged",
     "def f():\n    print(list(iter([0, 1])))\n"
     "    it = iter([0, 1])\n    print(next(it))\nf()",
     "[0, 1]\n0\n"),
]


def test_iter_bool_elements_kind_cases():
    for label, src, want in CASES:
        got = _run(src)
        assert got == want, f"{label}: {src!r} printed {got!r}, want {want!r}"


if __name__ == '__main__':
    test_iter_bool_elements_kind_cases()
    print("PASS: iter bool element kinds")
