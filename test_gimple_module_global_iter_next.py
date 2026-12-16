#!/usr/bin/env python3
"""A module-global iterator read back from its boxed int64_t global field.

`it = iter([1, 2])` at module scope builds the in-TU `_ListIter... *` pointer
and stores it in `_root_globals.it` (an `int64_t`).  The later bare read loads
that word into an `int64_t` temp whose real pointer type lives only in
`_actual_types`; `next(it)` resolved that type for the `__next__` dispatch
and then handed the raw `int64_t` temp to the `_ListIter... *` parameter,
so gcc refused the generated C with `-Wint-conversion` (pointer from
integer).  The call site now casts the resolved receiver through the shared
coercion chokepoint before the call.  The same global read from inside a
function body is also covered: Phase 1.7 records the factory call's struct
pointer type (`_global_actual_types`) so the per-function read knows the
boxed word's real type even though `_toplevel` has not run the store yet.

Run:  python3 test_gimple_module_global_iter_next.py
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


# (label, source, exact stdout) -- the doc's broken repro first, then the
# neighboring shapes that route through the same global-read/next() path.
CASES = [
    ("doc repro: module-global iterator, one next()",
     "it = iter([1, 2])\nprint(next(it))\n",
     "1\n"),
    ("module-global iterator advances across calls",
     "it = iter([1, 2])\nprint(next(it))\nprint(next(it))\n",
     "1\n2\n"),
    ("module-global iterator over strings",
     "it = iter(['a', 'b'])\nprint(next(it))\n",
     "a\n"),
    ("module-global iterator exhaustion raises StopIteration",
     "it = iter([1])\nprint(next(it))\n"
     "try:\n    next(it)\nexcept StopIteration:\n    print('done')\n",
     "1\ndone\n"),
    ("two module-global iterators do not alias",
     "a = iter([1, 2])\nb = iter([3, 4])\n"
     "print(next(a), next(b), next(a))\n",
     "1 3 2\n"),
    ("local iterator inside a function stays working",
     "def f():\n    it = iter([1, 2])\n    print(next(it))\nf()\n",
     "1\n"),
    ("doc repro: module-global iterator read inside a function",
     "it = iter([1, 2])\ndef f():\n    print(next(it))\nf()\n",
     "1\n"),
    ("module-global iterator advances across next() calls inside a function",
     "it = iter([1, 2])\ndef f():\n    print(next(it))\n    print(next(it))\nf()\n",
     "1\n2\n"),
]


def test_module_global_iter_next_cases():
    for label, src, want in CASES:
        got = _run(src)
        assert got == want, f"{label}: {src!r} printed {got!r}, want {want!r}"


if __name__ == '__main__':
    test_module_global_iter_next_cases()
    print("PASS: module-global iterator next()")
