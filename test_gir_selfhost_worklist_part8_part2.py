#!/usr/bin/env python3
"""GIR self-host worklist part 8 part 2: spread calls to a `*extra` callee
with keyword-only parameters and no `**kwargs`.

`def g(name, retries=3, *extra, verbose=False)` has no `**kwargs` slot, so a
spread call used to bind by position: `retries` received the forwarded dict's
bits (or a padded `0`), and the written `True` was lost. CPython binds
`retries=3` (its declared default) and `verbose=True` from the dict.

Expected stdout is CPython's, checked 2026-12-10.
"""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gimple_runner import compile_mojo_to_gimple_exe
from exec_budget import run_captured  # noqa: E402

G_DEF = '''
def g(name, retries=3, *extra, verbose=False):
    return name + "/" + str(retries) + "/" + str(len(extra)) + "/" + str(verbose) + "/" + str(None)
'''

CASES = [
    (
        'dict_spread',
        G_DEF + '''
def main():
    print(g("a", **{"verbose": True}))
main()
''',
        'a/3/0/True/None\n',
    ),
    (
        # A written False in the `**` mapping is read boxed and must stay
        # False: a bool slot is boxed once, not again by the omitted-argument
        # pass (`_box_param_call_args`), which printed it as True.
        'dict_spread_false',
        G_DEF + '''
def main():
    print(g("a", **{"verbose": False}))
main()
''',
        'a/3/0/False/None\n',
    ),
    (
        'list_spread_expr',
        G_DEF + '''
def main():
    print(g("a", *[]))
main()
''',
        'a/3/0/False/None\n',
    ),
    (
        'list_spread_statement',
        '''
def g(name, retries=3, *extra, verbose=False):
    print(name + "/" + str(retries) + "/" + str(len(extra)) + "/" + str(verbose))

def main():
    g("a", *[])
main()
''',
        'a/3/0/False\n',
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
    print(f"OK: {len(CASES)} spread-call cases match CPython")
    return 0


if __name__ == "__main__":
    sys.exit(main())
