#!/usr/bin/env python3
"""Regression for the three zip target-bind defects: `a is None` answering
True for the integer 0 on a zip target, single-argument zip binding garbage
(statement) / nothing (comprehension), and a bare-element two-argument zip
comprehension over literal lists appending nothing.

Each case compiles a small program through the gimple runner, runs it, and
compares stdout exactly. The mixed-literal and nested-tuple cases guard the
proven-int mark and the boxed nested-slot read from over-firing.

Run with: python3 tools/memslot.py --gb 8 --label zip-target-bind -- python3 test_zip_target_bind_defects_regress.py
"""

import subprocess
import sys

sys.path.insert(0, '.')
from test_gimple_runner import compile_mojo_to_gimple_exe

CASES = [
    # Shape 1: `is None` on a proven-int zip target, variables.
    (
        "compr-isnone-var",
        "xs = [0, 7]\nys = [10, 20]\nprint([a is None for a, b in zip(xs, ys)])\n",
        "[False, False]\n",
    ),
    (
        "stmt-isnone-var",
        "xs = [0, 7]\nys = [10, 20]\nfor a, b in zip(xs, ys):\n    print(a is None, b is None)\n",
        "False False\nFalse False\n",
    ),
    # Shape 1 on literal lists (the same zip comprehension also covers the
    # shape-3 empty-append defect below).
    (
        "compr-isnone-lit",
        "print([a is None for a, b in zip([0, 7], [10, 20])])\n",
        "[False, False]\n",
    ),
    # Shape 2: single-argument zip, statement and comprehension forms.
    (
        "stmt-bare-1zip",
        "for a in zip([0, 7]):\n    print(a)\n",
        "(0,)\n(7,)\n",
    ),
    (
        "stmt-1tuple-1zip",
        "for (a,) in zip([0, 7]):\n    print(a)\n",
        "0\n7\n",
    ),
    (
        "compr-bare-1zip-lit",
        "print([a for a in zip([0, 7])])\n",
        "[(0,), (7,)]\n",
    ),
    (
        "compr-bare-1zip-var",
        "xs = [0, 7]\nprint([a for a in zip(xs)])\n",
        "[(0,), (7,)]\n",
    ),
    # Shape 3: bare-element two-argument zip comprehension over literals.
    (
        "compr-bare-lit",
        "print([a for a, b in zip([0, 7], [10, 20])])\n",
        "[0, 7]\n",
    ),
    # Guards: a mixed (kinds-row) sequence is NOT proven-int -- its None slot
    # must still answer True and its 0 must still print `0 False`.
    (
        "compr-mixed-isnone",
        "print([a is None for a, b in zip([0, None], [10, 20])])\n",
        "[False, True]\n",
    ),
    (
        "stmt-mixed-isnone",
        "for a, b in zip([0, None], [10, 20]):\n    print(a, a is None)\n",
        "0 False\nNone True\n",
    ),
    # Guards: nested tuple slots in a zip comprehension keep their kind --
    # a string slot appends as a string, int slots still do arithmetic.
    (
        "compr-nested-str",
        "print([a for (a, b), c in zip([('p', 'q'), ('r', 's')], [1, 2])])\n",
        "['p', 'r']\n",
    ),
    (
        "compr-nested-int",
        "print([a + b + c for (a, b), c in zip([(1, 2), (3, 4)], [10, 20])])\n",
        "[13, 27]\n",
    ),
    # Sibling crash found while testing the zip shapes: a nested tuple
    # target over `enumerate(zip(...))` read the zip result's pair-spec
    # LIST as a single element type and raised `'list' object has no
    # attribute 'strip'` in both loop forms.
    (
        "stmt-enum-zip-nested",
        "for i, (a, b) in enumerate(zip([0, 7], [10, 20])):\n    print(i, a, b)\n",
        "0 0 10\n1 7 20\n",
    ),
    (
        "compr-enum-zip-nested",
        "print([i + a for i, (a, b) in enumerate(zip([0, 7], [10, 20]))])\n",
        "[0, 8]\n",
    ),
    (
        "compr-enum-zip-nested-str",
        "print([a for i, (a, b) in enumerate(zip(['x', 'y'], [1, 2]))])\n",
        "['x', 'y']\n",
    ),
    # Guard: a comprehension target shadows, then restores, the outer name.
    (
        "compr-shadow",
        "a = 99\nprint([a for a, b in zip([0, 7], [10, 20])])\nprint(a)\n",
        "[0, 7]\n99\n",
    ),
]


def test_zip_target_bind_defects():
    failures = 0
    for name, src, want in CASES:
        try:
            exe = compile_mojo_to_gimple_exe(src)
            r = subprocess.run([exe], capture_output=True, text=True, timeout=10)
        except Exception as e:
            failures += 1
            print(f"FAIL {name}: compile raised: {str(e)[:800]}")
            continue
        if r.returncode != 0 or r.stdout != want:
            failures += 1
            print(f"FAIL {name}: want {want!r} got {r.stdout!r} rc={r.returncode}")
            if r.stderr:
                print(f"  stderr: {r.stderr[:500]}")
        else:
            print(f"OK {name}")
    assert failures == 0, f"{failures} zip target-bind case(s) failed"


if __name__ == "__main__":
    test_zip_target_bind_defects()
    print("zip target-bind defects regression: all cases pass")
