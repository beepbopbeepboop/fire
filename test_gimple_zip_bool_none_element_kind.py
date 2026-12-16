#!/usr/bin/env python3
"""Value-form `zip` over bool/`None` elements must keep each element's kind.

`list(zip([True, False]))` printed `[(1,), (0,)]` and `list(zip([None,
None]))` printed `[(0,), (0,)]` in both literal and variable forms: the
literal-elaboration materializer (`_materialize_in_tu_wrapper`) appended a
`_Bool` tuple field as a raw int, `_zip_elem_kind` never answered 'b' for a
bool element type, and the one-input kinded path defaulted an unknown kind to
'i' instead of reading the source's own kinds row.  The >2-input chain also
nested `((a, b), c)` instead of flat n-tuples while doing so.

Run:  python3 test_gimple_zip_bool_none_element_kind.py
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


# (label, source, exact stdout) -- the bug doc's four repros at arities 1, 2
# and 3 (literal and variable forms), plus the static-`_Bool` local path, the
# mixed-row zero-slot guard, a >3 chain and a nested-tuple input guard.
CASES = [
    ("1-input bool literal",
     "print(list(zip([True, False])))",
     "[(True,), (False,)]\n"),
    ("1-input bool variable",
     "xs = [True, False]\nprint(list(zip(xs)))",
     "[(True,), (False,)]\n"),
    ("1-input None literal",
     "print(list(zip([None, None])))",
     "[(None,), (None,)]\n"),
    ("1-input None variable",
     "xs = [None, None]\nprint(list(zip(xs)))",
     "[(None,), (None,)]\n"),
    ("2-input bool literal",
     "print(list(zip([True, False], [False, True])))",
     "[(True, False), (False, True)]\n"),
    ("2-input bool variable",
     "xs = [True, False]\nys = [False, True]\nprint(list(zip(xs, ys)))",
     "[(True, False), (False, True)]\n"),
    ("2-input None literal",
     "print(list(zip([None, None], [None, None])))",
     "[(None, None), (None, None)]\n"),
    ("2-input None variable",
     "xs = [None, None]\nprint(list(zip(xs, xs)))",
     "[(None, None), (None, None)]\n"),
    ("3-input bool literal",
     "print(list(zip([True, False], [True, False], [True, False])))",
     "[(True, True, True), (False, False, False)]\n"),
    ("3-input bool variable",
     "xs = [True, False]\nprint(list(zip(xs, xs, xs)))",
     "[(True, True, True), (False, False, False)]\n"),
    ("3-input None literal",
     "print(list(zip([None, None], [None, None], [None, None])))",
     "[(None, None, None), (None, None, None)]\n"),
    ("3-input None variable",
     "xs = [None, None]\nprint(list(zip(xs, xs, xs)))",
     "[(None, None, None), (None, None, None)]\n"),
    ("local static-bool variable, 1-input",
     "def f():\n    xs = [True, False]\n    print(list(zip(xs)))\nf()",
     "[(True,), (False,)]\n"),
    ("local mixed int/bool/None row, zero first",
     "def f():\n    a = [0, 7]\n    b = [True, False]\n"
     "    c = [None, None]\n    print(list(zip(a, b, c)))\nf()",
     "[(0, True, None), (7, False, None)]\n"),
    ("4-input bool variable chain",
     "xs = [True, False]\nprint(list(zip(xs, xs, xs, xs)))",
     "[(True, True, True, True), (False, False, False, False)]\n"),
    ("nested-tuple input is not flattened",
     "print(list(zip([(1, 2)], [3], [4])))",
     "[((1, 2), 3, 4)]\n"),
]


def test_zip_bool_none_element_kind_cases():
    for label, src, want in CASES:
        got = _run(src)
        assert got == want, f"{label}: {src!r} printed {got!r}, want {want!r}"


if __name__ == '__main__':
    test_zip_bool_none_element_kind_cases()
    print("PASS: zip bool/None element kind")
