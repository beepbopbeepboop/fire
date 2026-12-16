#!/usr/bin/env python3
"""Regression test: `for <target> in <var>` over a variable holding an
enumerate wrapper, plus `next(<var>)` over the same variable.

Bug: bug:CODEGEN_enumerate_wrapper_for_over_var.  A module-level
`x = enumerate([...])` stores the in-TU wrapper pointer in a boxed
`int64_t` globals field; its read-back is typed as an `int64_t` word
whose real pointer type lives only in `_actual_types`.  The struct-iter
loop passed that word straight to the wrapper's `__next__` (gcc:
"makes pointer from integer without a cast"), the multi-target unpack
looked for the factory record on the iterable CALL node and, finding
none for a variable, declared the whole tuple target as one variable,
and generic `next` elaboration inferred `IteratorType := Int64` from the
word-typed receiver, emitting an undefined `next_12_IteratorType_5_Int64`
call.  Function-scope multi targets had the same missing slot-ctype
lookup (`int64_t (i, v);`).

The four target/inner combinations from the doc are covered first, then
`next(x)` and the function-scope guards.

Run:  python3 test_gimple_enumerate_wrapper_for_over_var.py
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
    ("doc repro: list inner, single target",
     "x = enumerate(['a', 'b'])\nfor p in x:\n    print(p)",
     "(0, 'a')\n(1, 'b')\n"),
    ("doc repro: list inner, multi target",
     "x = enumerate(['a', 'b'])\nfor i, v in x:\n    print(i, v)",
     "0 a\n1 b\n"),
    ("doc repro: siter inner, single target",
     "s = 'ab'\nx = enumerate(s.bytes())\nfor p in x:\n    print(p)",
     "(0, 97)\n(1, 98)\n"),
    ("doc repro: siter inner, multi target",
     "s = 'ab'\nx = enumerate(s.bytes())\nfor i, v in x:\n    print(i, v)",
     "0 97\n1 98\n"),
    ("adjacent symptom: next(variable) over list wrapper",
     "x = enumerate(['a', 'b'])\nprint(next(x))",
     "(0, 'a')\n"),
    ("adjacent symptom: next(variable) over siter wrapper",
     "s = 'ab'\nx = enumerate(s.bytes())\nprint(next(x))",
     "(0, 97)\n"),
    ("function-scope list wrapper, single target guard",
     "def f():\n    x = enumerate(['a', 'b'])\n    for p in x:\n        print(p)\nf()",
     "(0, 'a')\n(1, 'b')\n"),
    ("function-scope list wrapper, multi target",
     "def f():\n    x = enumerate(['a', 'b'])\n    for i, v in x:\n        print(i, v)\nf()",
     "0 a\n1 b\n"),
    ("function-scope siter wrapper, multi target",
     "def f():\n    s = 'ab'\n    x = enumerate(s.bytes())\n"
     "    for i, v in x:\n        print(i, v)\nf()",
     "0 97\n1 98\n"),
    ("module-global wrapper read inside a function",
     "x = enumerate(['a', 'b'])\ndef f():\n    for i, v in x:\n"
     "        print(i, v)\nf()",
     "0 a\n1 b\n"),
    ("module-global siter wrapper read inside a function",
     "s = 'ab'\nx = enumerate(s.bytes())\ndef f():\n    for i, v in x:\n"
     "        print(i, v)\nf()",
     "0 97\n1 98\n"),
]


def test_enumerate_wrapper_for_over_var():
    for label, src, want in CASES:
        got = _run(src)
        assert got == want, f"{label}: {src!r} printed {got!r}, want {want!r}"


if __name__ == '__main__':
    test_enumerate_wrapper_for_over_var()
    print("PASS: enumerate wrapper over variable")
