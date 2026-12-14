#!/usr/bin/env python3
"""Regression: a METHOD declaring `*extra` between defaulted parameters.

GIR self-host worklist part 8 part 3 (method-call `*args` default padding). Omitted trailing arguments of a
method call must pad each slot with its OWN declared default (resolved by
parameter name), and the `*extra` slot with an empty pack -- never a bare 0
(which reads as a one-element/garbage MojoList downstream), and never a
shifted default. The same `*args` slot alignment feeds the bool-boxing of
arguments, so a FREE function with the same signature is pinned too.
"""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gimple_codegen import compile_to_gimple
from test_gimple_runner import compile_mojo_to_gimple_exe
from exec_budget import run_captured  # noqa: E402

METHOD_SRC = '''
class C:
    def m(self, first=111, *extra, need=222, flag=False):
        print(first)
        print(len(extra))
        print(need)
        print(flag)

def main():
    c = C()
    c.m()
    c.m(7, 8, flag=True)
    c.m(7, need=5)

main()
'''

# CPython's output for METHOD_SRC.
METHOD_EXPECTED = "111\n0\n222\nFalse\n7\n1\n222\nTrue\n7\n0\n5\nFalse\n"

# Only the calls that pass an argument: the zero-argument free call `f()` is
# the ordinary free-function padding path (bugs/GIR_selfhost_worklist-part8-
# part1.md), not this part's subject.
FREE_SRC = '''
def f(first=111, *extra, need=222, flag=False):
    print(first)
    print(len(extra))
    print(need)
    print(flag)

def main():
    f(7, 8, flag=True)
    f(7, need=5)

main()
'''

# CPython's output for FREE_SRC.
FREE_EXPECTED = "7\n1\n222\nTrue\n7\n0\n5\nFalse\n"


def run_exe(src: str) -> tuple[int, str, str]:
    exe = compile_mojo_to_gimple_exe(src)
    r = run_captured([exe],  text=True)
    return r.returncode, r.stdout, r.stderr


def check_method_extra_not_literal_zero() -> str | None:
    """Text guard: no `C_m` call passes a bare `0` for the `*extra` slot
    (the third argument after the receiver). Stdout equality alone could
    pass vacuously if the calls were rewritten; this pins the emitted shape."""
    c_code = compile_to_gimple(METHOD_SRC, do_imports=False)
    calls = [ln.strip() for ln in c_code.splitlines() if 'C_m (c, ' in ln]
    if len(calls) != 3:
        return f"expected 3 `C_m (c, ...)` calls, found {len(calls)}: {calls}"
    for ln in calls:
        args = [a.strip() for a in ln[ln.index('(') + 1:ln.rindex(')')].split(',')]
        # args[0] is the receiver `c`, args[1] the `first` slot, args[2] `extra`.
        if args[2] == '0':
            return f"`*extra` slot passed a bare 0: {ln}"
    return None


def main() -> int:
    failed = False

    guard = check_method_extra_not_literal_zero()
    if guard is not None:
        print(f"FAIL (text guard): {guard}")
        failed = True

    for name, src, expected in (('method', METHOD_SRC, METHOD_EXPECTED),
                                ('free', FREE_SRC, FREE_EXPECTED)):
        code, out, err = run_exe(src)
        if code != 0:
            print(f"FAIL ({name}): exit code {code}\nstdout: {out}\nstderr: {err}")
            failed = True
        elif out != expected:
            print(f"FAIL ({name}): stdout mismatch\n--- expected\n{expected}--- got\n{out}")
            failed = True

    if failed:
        return 1
    print("PASS")
    return 0


if __name__ == '__main__':
    sys.exit(main())
