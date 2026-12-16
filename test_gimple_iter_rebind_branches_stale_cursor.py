#!/usr/bin/env python3
"""An iterator name rebound by a different `iter(...)` keeps a stale cursor.

`_try_bind_iter_cursor` creates a per-name cursor record (container, cursor
temp, total length, element kind).  A later `it = iter(<other container>)`
used to hit the rebind gate (`_rebind and itc.has_cursor(...)`) and fall to
the generic `iter()` identity assignment: the local got the new container,
while the registry still described the first one.  A sibling-branch rebind
like

    if c:
        it = iter([False, True])
    else:
        it = iter([1, 2])
    return next(it)

then read the else branch's pointer through the then branch's cursor and
element kind (printed `0` and crashed, where CPython prints `False` and `1`),
and sequential `it = iter([1, 2]); it = iter([3, 4]); next(it)` silently
printed `0` instead of `3`.

The cursor record cannot be rebound in place without carrying two element
kinds, so the conflict is refused at the gate and the module falls back to
source interpretation, which runs the program correctly.

Run:  python3 test_gimple_iter_rebind_branches_stale_cursor.py
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_gimple_runner import compile_mojo_to_gimple_exe

REFUSAL = "is rebound to a different iterable while it already has a cursor"

# (label, source) -- every shape names a cursor local rebound to a DIFFERENT
# container.  Sibling branches is the doc's repro; the sequential one is the
# straight-line form of the same root cause (it printed 0 for 3 before).
REFUSED_CASES = [
    ("doc repro: sibling branches to bool and int lists",
     "def g(c):\n"
     "    if c:\n"
     "        it = iter([False, True])\n"
     "    else:\n"
     "        it = iter([1, 2])\n"
     "    return next(it)\n"
     "print(g(True))\n"
     "print(g(False))\n"),
    ("sequential rebind to a new list",
     "def g():\n"
     "    it = iter([1, 2])\n"
     "    it = iter([3, 4])\n"
     "    return next(it)\n"
     "print(g())\n"),
    ("rebind to the same named container resets the cursor",
     "def g():\n"
     "    xs = [1, 2, 3]\n"
     "    it = iter(xs)\n"
     "    print(next(it))\n"
     "    it = iter(xs)\n"
     "    return next(it)\n"
     "print(g())\n"),
]

# (label, source, expected stdout) -- shapes the refusal must NOT catch.
ALLOWED_CASES = [
    ("iter(items) over a plain parameter creates its first cursor",
     "def f(items):\n"
     "    items = iter(items)\n"
     "    print(next(items))\n"
     "    for x in items:\n"
     "        print(x)\n"
     "f([1, 2, 3])\n",
     "1\n2\n3\n"),
    ("iter(it) on the cursor itself is a no-op",
     "def g():\n"
     "    it = iter([1, 2, 3])\n"
     "    print(next(it))\n"
     "    it = iter(it)\n"
     "    print(next(it))\n"
     "    for x in it:\n"
     "        print(x)\n"
     "g()\n",
     "1\n2\n3\n"),
    ("ordinary iterator binding still compiles and runs",
     "def g():\n"
     "    it = iter([4, 5])\n"
     "    print(next(it))\n"
     "    print(next(it))\n"
     "g()\n",
     "4\n5\n"),
]


def _refuses(src, label):
    try:
        compile_mojo_to_gimple_exe(src)
    except RuntimeError as e:
        assert REFUSAL in str(e), (
            f"{label}: refused with an unexpected message: {e}")
        return
    except Exception as e:
        raise AssertionError(
            f"{label}: raised {type(e).__name__} instead of the refusal: {e}")
    raise AssertionError(f"{label}: compiled instead of refusing")


def _run(src):
    exe = compile_mojo_to_gimple_exe(src)
    out = subprocess.run([exe], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, (
        f"{src!r}: rc={out.returncode} err={out.stderr!r}")
    return out.stdout


def test_refused_cases():
    for label, src in REFUSED_CASES:
        _refuses(src, label)


def test_allowed_cases():
    for label, src, want in ALLOWED_CASES:
        got = _run(src)
        assert got == want, f"{label}: printed {got!r}, want {want!r}"


if __name__ == '__main__':
    test_refused_cases()
    test_allowed_cases()
    print("PASS: iterator cursor rebind refusal")
