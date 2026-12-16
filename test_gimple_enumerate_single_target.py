#!/usr/bin/env python3
"""Regression test: a single-target `for x in enumerate(...)` binds the PAIR.

Bug: bug:CODEGEN_for_enumerate_single_target_binds_index. The enumerate
lowerings put a bare target's name in the index slot and read the element into
an internal `_enum_val` the user never saw, so `for x in enumerate(['a', 'b'])`
printed `0` / `1` where CPython (and this tree's interpreter) bind `(0, 'a')` /
`(1, 'b')`. A single target binds the whole (index, element) pair as a marked
2-slot tuple list; a tuple target still unpacks the pair's slots. The same rule
holds for every enumerate arm: a list, a `char *` string, a `bytes` iterator
(`s.bytes()`), a generator, and a comprehension.

The two-target, starred-slot and list(enumerate(...)) forms already worked and
are pinned here as guards so the fix cannot move them.

Run:  python3 test_gimple_enumerate_single_target.py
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


# (label, source, exact stdout) -- the doc's two single-target repros first,
# then the rest of the enumerate arms and the guards that must not move.
CASES = [
    ("str list single target",
     "for x in enumerate(['a', 'b']):\n    print(x)",
     "(0, 'a')\n(1, 'b')\n"),
    ("bytes list single target",
     "for x in enumerate([b'a', b'b']):\n    print(x)",
     "(0, b'a')\n(1, b'b')\n"),
    ("int list single target with start",
     "for x in enumerate([10, 20], 5):\n    print(x)",
     "(5, 10)\n(6, 20)\n"),
    ("char* string single target",
     "for x in enumerate('ab'):\n    print(x)",
     "(0, 'a')\n(1, 'b')\n"),
    ("bytes iterator single target",
     "s = 'ab'\nfor x in enumerate(s.bytes()):\n    print(x)",
     "(0, 97)\n(1, 98)\n"),
    # bug:CODEGEN_enumerate_siter_bytes_start_unregistered (2026-12-16): the
    # optional positional `start` over an in-TU bytes iterator. Before the
    # fix the elab seed gate only registered `_SIterBytes` / `_SIterEnumPair`
    # for `len(args) == 1`, so these two forms failed at gcc with
    # `unknown type name '_SIterEnumPair'`.
    ("bytes iterator single target with start",
     "s = 'ab'\nfor x in enumerate(s.bytes(), 2):\n    print(x)",
     "(2, 97)\n(3, 98)\n"),
    ("bytes iterator two-target with start",
     "s = 'ab'\nfor i, v in enumerate(s.bytes(), 2):\n    print(i, v)",
     "2 97\n3 98\n"),
    ("bytes iterator single target with keyword start",
     "s = 'ab'\nfor x in enumerate(s.bytes(), start=2):\n    print(x)",
     "(2, 97)\n(3, 98)\n"),
    ("generator single target",
     "def g():\n    yield 7\n    yield 8\nfor x in enumerate(g()):\n    print(x)",
     "(0, 7)\n(1, 8)\n"),
    ("comprehension single target",
     "print([x for x in enumerate(['a', 'b'])])",
     "[(0, 'a'), (1, 'b')]\n"),
    ("mixed-kind list single target",
     "for x in enumerate(['', 0, None]):\n    print(x)",
     "(0, '')\n(1, 0)\n(2, None)\n"),
    ("indexing the bound pair",
     "for x in enumerate(['a', 'b']):\n    print(x[0], x[1])",
     "0 a\n1 b\n"),
    ("two-target str guard",
     "for i, v in enumerate(['a', 'b']):\n    print(i, v)",
     "0 a\n1 b\n"),
    ("two-target bytes guard",
     "for i, v in enumerate([b'a', b'b']):\n    print(i, v)",
     "0 b'a'\n1 b'b'\n"),
    ("starred guard",
     "for i, *rest in enumerate(['a', 'b']):\n    print(i, rest)",
     "0 ['a']\n1 ['b']\n"),
    ("value-form guard",
     "print(list(enumerate(['a', 'b'])))",
     "[(0, 'a'), (1, 'b')]\n"),
]


def test_enumerate_single_target_binds_pair():
    for label, src, want in CASES:
        got = _run(src)
        assert got == want, f"{label}: {src!r} printed {got!r}, want {want!r}"


if __name__ == '__main__':
    test_enumerate_single_target_binds_pair()
    print("PASS: enumerate single target binds the pair")
