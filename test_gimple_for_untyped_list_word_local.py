#!/usr/bin/env python3
"""A for-loop target over a bare (unknown-element) list stays a word.

The loop variable is an object element from an untyped list, then reused as
a string later: the pre-pass must not collapse it to `char *` from the later
string assignment alone, or the object arrives as text.

Run:  python3 test_gimple_for_untyped_list_word_local.py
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
    ("object from bare list, reused as str",
     r"""
class Node:
    def __init__(self, name):
        self.name = name

def names_node(owner, node):
    return isinstance(node, Node)

def collect(node, out: list):
    out.append(node)

def through_list(owner, node):
    alts: list = []
    collect(node, alts)
    found = []
    for a in alts:
        if names_node(owner, a):
            found.append(a.name)
    for part in ["x", "y"]:
        a = part.upper()
        found.append(a)
    return found

def main():
    n = Node("str")
    print(through_list(None, n))

main()
""",
     "['str', 'X', 'Y']\n"),
]


def test_for_untyped_list_word_local():
    for label, src, want in CASES:
        got = _run(src)
        assert got == want, f"{label}: {src!r} printed {got!r}, want {want!r}"


if __name__ == '__main__':
    test_for_untyped_list_word_local()
    print("PASS: for-loop unknown-element word local")
