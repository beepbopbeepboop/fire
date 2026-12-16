#!/usr/bin/env python3
"""Top-level tuple-target list comprehension must not mint an unwritten local.

`a = 99` at module level lives in `_root_globals.a`. The tuple-target arm of
`_compr_list_loop` used to pre-declare every leaf target name with a bare
`_declare_var` before `_compr_bind_target` made the shadow decision: with no
`var_types` entry for a module global at top level, that minted a local
`int64_t a;` nothing ever wrote, and the post-comprehension `print(a)` resolved
that uninitialized local (printing garbage -- an argv[0] pointer before the
tuple-slot fix changed the stack layout, `0` after). The single-target and
zip tuple-target spellings never had the pre-declaration and both printed 99.

Run:  python3 test_gimple_toplevel_tuple_compr_shadow.py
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
# three neighboring shapes it measured as working, then wider tuple targets
# that route through the same shadowed-slot bookkeeping.
CASES = [
    ("top-level tuple target over literal pairs",
     "a = 99\nprint([a for a, b in [(0, 10)]])\nprint(a)\n",
     "[0]\n99\n"),
    ("function-local tuple target",
     "def main():\n"
     "    a = 99\n"
     "    print([a for a, b in [(0, 10)]])\n"
     "    print(a)\n"
     "main()\n",
     "[0]\n99\n"),
    ("top-level single target",
     "a = 99\nprint([a for a in [1, 2]])\nprint(a)\n",
     "[1, 2]\n99\n"),
    ("top-level zip tuple target",
     "a = 99\nprint([a for a, b in zip([0, 7], [10, 20])])\nprint(a)\n",
     "[0, 7]\n99\n"),
    ("top-level three-name tuple target",
     "a = 99\nb = 98\n"
     "print([(a, b) for a, b, c in [(1, 2, 3), (4, 5, 6)]])\n"
     "print(a)\nprint(b)\n",
     "[(1, 2), (4, 5)]\n99\n98\n"),
    ("top-level nested tuple target",
     "a = 99\nprint([a for a, (b, c) in [(1, (2, 3))]])\nprint(a)\n",
     "[1]\n99\n"),
    ("top-level starred tuple target",
     "a = 99\nprint([a for a, *rest in [(1, 2, 3)]])\nprint(a)\n",
     "[1]\n99\n"),
]


def test_toplevel_tuple_compr_shadow_cases():
    for label, src, want in CASES:
        got = _run(src)
        assert got == want, f"{label}: {src!r} printed {got!r}, want {want!r}"


if __name__ == '__main__':
    test_toplevel_tuple_compr_shadow_cases()
    print("PASS: top-level tuple-target comprehension shadow")
