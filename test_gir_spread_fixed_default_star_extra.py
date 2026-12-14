#!/usr/bin/env python3
"""GIR spread: a `*` spread against a callee whose FIXED parameter has a
default and which is followed by `*extra` (no `**kwargs`).

`def k(a=3, *extra)` / `k(*[])` used to bind a phantom element into `extra`
(`len(extra)` was 1): the binder's already-packed `*extra` tuple was wrapped
into a one-element list again by `_emit_call`'s trailing-`'...'` packer. A
bool default (`def k(flag=False, *extra)`) was boxed twice when the spread was
empty (printed `True` for `False`), and a bool ELEMENT spread from a list
(`k(*[True])`, or `k(*xs)` with `xs = [True]`) arrived as the integer `1`
because `mojo_args_extend_word` stripped the bool box to its bare word.

Expected stdout is CPython's, checked 2026-12-11.
"""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gimple_runner import compile_mojo_to_gimple_exe
from exec_budget import run_captured  # noqa: E402

CASES = [
    (
        'int_default_empty_spread',
        'def k(a=3, *extra):\n'
        '    print(a, len(extra))\n'
        'def main():\n'
        '    k(*[])\n'
        'main()\n',
        '3 0\n',
    ),
    (
        'int_default_one_element_spread',
        'def k(a=3, *extra):\n'
        '    print(a, len(extra))\n'
        'def main():\n'
        '    k(*[7])\n'
        'main()\n',
        '7 0\n',
    ),
    (
        'int_default_three_element_spread',
        'def k(a=3, *extra):\n'
        '    print(a, len(extra), extra)\n'
        'def main():\n'
        '    k(*[7, 8, 9])\n'
        'main()\n',
        '7 2 (8, 9)\n',
    ),
    (
        'bool_default_empty_spread',
        'def h(flag=False, *extra):\n'
        '    print(flag, len(extra))\n'
        'def main():\n'
        '    h(*[])\n'
        'main()\n',
        'False 0\n',
    ),
    (
        'bool_default_true_spread',
        'def h(flag=False, *extra):\n'
        '    print(flag, len(extra))\n'
        'def main():\n'
        '    h(*[True])\n'
        'main()\n',
        'True 0\n',
    ),
    (
        'bool_default_false_spread',
        'def h(flag=False, *extra):\n'
        '    print(flag, len(extra))\n'
        'def main():\n'
        '    h(*[False])\n'
        'main()\n',
        'False 0\n',
    ),
    (
        'bool_default_int_element_spread',
        'def h(flag=False, *extra):\n'
        '    print(flag, len(extra))\n'
        'def main():\n'
        '    h(*[1])\n'
        'main()\n',
        '1 0\n',
    ),
    (
        'bool_default_mixed_spread',
        'def h(flag=False, *extra):\n'
        '    print(flag, len(extra), extra)\n'
        'def main():\n'
        '    h(*[True, 5, "s"])\n'
        'main()\n',
        "True 2 (5, 's')\n",
    ),
    (
        'bool_element_from_list_variable',
        'def h(flag=False, *extra):\n'
        '    print(flag, len(extra))\n'
        'def main():\n'
        '    xs = [True]\n'
        '    h(*xs)\n'
        'main()\n',
        'True 0\n',
    ),
    (
        'positional_then_spread',
        'def k(a, *extra):\n'
        '    print(a, len(extra))\n'
        'def main():\n'
        '    k("x", *[1, 2])\n'
        'main()\n',
        'x 2\n',
    ),
]


def run_case(src: str) -> tuple[int, str, str]:
    exe = compile_mojo_to_gimple_exe(src)
    r = run_captured([exe],  text=True)
    return r.returncode, r.stdout, r.stderr


def main() -> int:
    failures = []
    for name, src, expected in CASES:
        rc, out, err = run_case(src)
        if rc != 0 or out != expected:
            failures.append((name, rc, out, expected, err))
    for name, rc, out, expected, err in failures:
        print(f"FAIL {name}: rc={rc}")
        print(f"  expected: {expected!r}")
        print(f"  got:      {out!r}")
        if err:
            print(f"  stderr:   {err.strip()}")
    if failures:
        return 1
    print(f"OK: {len(CASES)} spread-into-*extra cases match CPython")
    return 0


if __name__ == "__main__":
    sys.exit(main())
