#!/usr/bin/env python3
"""`print(*xs)` with a run-time-sized list prints the ELEMENTS, not the list.

A statically sized spread (`print(*[1, 2, 3])`) is spliced into its elements
before `_gen_print` lowers anything (`test_gir_spread_static_literal_args.py`).
A spread whose length is only known at run time has no static part list, so
the static argument lowering used to hand it over as ONE value and print the
container's repr: `xs = [1, 2, 3]; print(*xs)` printed `[1, 2, 3]` where CPython
prints `1 2 3`.

The fix (`mojo/backend_gimple/emit_infra._gen_print`, `_emit_runtime_spread`)
prints each run-time spread element by element: `mojo_str_spread_list` spells
them by their own kinds, and a run-time flag decides which separators are owed,
so a spread mixed with other arguments (`print(a, *xs, b)`, including an empty
`xs`) prints exactly CPython's separators. Ordinary arguments keep their
per-argument arms; `file=`/`end=` are handled as for any print. The programs
here are compiled with the reference GIMPLE backend, run, and compared with
CPython on the same text: stdout and exit code must match. Each one differed
before the fix.

Run under `python3 tools/memslot.py --gb 8 --label x --`.
"""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from test_gimple_runner import compile_mojo_to_gimple_exe  # noqa: E402

PROGRAMS = {
    # The bug as filed: a list held in a local, and a tuple forwarded through
    # a parameter. Both printed the container repr before the fix.
    'list_local': 'def g():\n    xs = [1, 2, 3]\n    print(*xs)\ng()\n',
    'tuple_param': 'def g(t):\n    print(*t)\ng((1, 2))\n',
    # The separator and terminator keywords apply between elements and after
    # the last one, exactly once each.
    'list_sep': 'def g():\n    xs = [1, 2, 3]\n    print(*xs, sep="-")\ng()\n',
    'list_end': 'def g():\n    xs = [1, 2]\n    print(*xs, end="!")\n    print("next")\ng()\n',
    'list_sep_and_end': 'def g():\n    xs = ["a", "b", "c"]\n'
                        '    print(*xs, sep=", ", end=".")\n    print("x")\ng()\n',
    # An empty run-time list prints nothing but the terminator.
    'empty_list': 'def g():\n    xs = []\n    print(*xs)\n    print("after")\ng()\n',
    'empty_list_sep_end': 'def g():\n    xs = []\n    print(*xs, sep="-", end="|")\n    print("after")\ng()\n',
    # Each element is spelled by its own kind: a str element prints its text
    # (not the quoted repr a list print shows), a float its float repr, and
    # None/True keep their Python spellings in a mixed list.
    'str_list': 'def g():\n    xs = ["ab", "cd"]\n    print(*xs)\ng()\n',
    'float_list': 'def g():\n    xs = [1.5, 2.0]\n    print(*xs, sep=" ")\ng()\n',
    'mixed_list': 'def g():\n    xs = [1, "a", 2.5, None, True]\n    print(*xs)\ng()\n',
    # `sep=None` and `end=None` are CPython's defaults (' ' and newline), for a
    # spread and for an ordinary argument list alike.
    'sep_none_spread': 'def g():\n    xs = [4, 5]\n    print(*xs, sep=None)\ng()\n',
    'sep_none_static_args': 'def g():\n    a = 4\n    b = 5\n    print(a, b, sep=None)\ng()\n',
    'end_none_spread': 'def g():\n    xs = [4, 5]\n    print(*xs, end=None)\n    print("after")\ng()\n',
    # A run-time spread mixed with other arguments: the separator before each
    # element (and before the argument after the spread) is printed only once
    # something has been printed, so an empty spread leaves exactly one
    # separator between its neighbours.
    'mixed_spread': 'def g():\n    a = 1\n    xs = [2, 3]\n    b = 4\n    print(a, *xs, b)\ng()\n',
    'mixed_spread_empty': 'def g():\n    a = 1\n    xs = []\n    b = 4\n    print(a, *xs, b)\ng()\n',
    'mixed_spread_sep_end': 'def g():\n    a = "x"\n    xs = ["y", "z"]\n    b = "w"\n'
                            '    print(a, *xs, b, sep="/", end="!")\n    print("n")\ng()\n',
    'leading_empty_spread': 'def g():\n    xs = []\n    a = 7\n    print(*xs, a)\ng()\n',
    'two_spreads_empty_first': 'def g():\n    xs = []\n    ys = [5, 6]\n    print(*xs, *ys, 9)\ng()\n',
    'two_spreads_both_empty': 'def g():\n    xs = []\n    ys = []\n    print(*xs, 8, *ys)\ng()\n',
    # A tuple whose length the compiler knows is spliced into its elements,
    # whichever way it is held; the elements are not spreads themselves.
    'tuple_local': 'def g():\n    t = (1, 2, 3)\n    print(*t)\n    print("a", *t, "b", sep=", ")\ng()\n',
    'tuple_global': 't = (1, "x")\nprint(*t)\n',
    'tuple_mixed_kinds': 'def g():\n    p = ("k", 1.5, None, True)\n    print(*p, end="!\\n")\ng()\n',
    'two_tuples_then_bool': 'def g():\n    t = (1, 2)\n    u = (3, 4)\n    b = True\n    print(*t, *u, b, None)\ng()\n',
    'list_tuple_literal': 'def g():\n    xs = [1]\n    t = (2, 3)\n    print(*xs, *t, *[4, True], *xs, False)\ng()\n',
    'varargs_forwarded': 'def f(*args):\n    print(*args)\n    print("n", *args)\nf(1, "x", 2.5)\nf()\n',
    # A dict spreads its keys, a set its members (materialized as a list).
    'dict_keys': 'def g():\n    d = {"k": 1, "j": 2}\n    print(*d)\ng()\n',
    # A spread used inside a loop prints the current list each time.
    'loop_spread': 'def g():\n    rows = [[1, 2], [3]]\n    for r in rows:\n        print(*r, sep=":")\ng()\n',
}


def cpython_stdout(src: str) -> tuple:
    py = subprocess.run([sys.executable, '-c', src], capture_output=True,
                        text=True, timeout=60)
    return py.returncode, py.stdout


class RuntimeStarSpreadPrintsElements(unittest.TestCase):
    def test_each_program_matches_cpython(self):
        for name, src in PROGRAMS.items():
            with self.subTest(name=name):
                ref_rc, ref_out = cpython_stdout(src)
                self.assertEqual(ref_rc, 0, '%s: CPython oracle failed' % name)
                exe = compile_mojo_to_gimple_exe(src)
                r = subprocess.run([exe], capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, ref_rc,
                                 '%s: exit %d, stderr=%r' % (name, r.returncode, r.stderr[-800:]))
                self.assertEqual(r.stdout, ref_out, '%s: stdout' % name)


if __name__ == '__main__':
    unittest.main(verbosity=2)
