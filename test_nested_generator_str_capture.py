#!/usr/bin/env python3
"""Regression: a nested sync generator that reads an enclosing STR local.

`label = "L"` in an enclosing def, read by a generator defined inside it.
The moved generator used to take the capture as an `object` parameter, so
the caller passed the raw `char *` cast to int64_t and the generator body
printed the pointer as an integer: a silently wrong result, exit 0.

Two shapes are pinned, each compared against CPython:
  * the generator is called directly by its enclosing def (the moved
    generator is a direct call with the capture ahead of the arguments);
  * the generator escapes (returned), so the closure trampoline starts the
    moved generator with the captured str.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import COMPILE_TIMEOUT_S, run_captured  # noqa: E402
FIRE = os.path.join(HERE, 'fire.py')

SRC_DIRECT = (
    'def outer(n):\n'
    '    label = "L"\n'
    '    def gen():\n'
    '        yield 0\n'
    '        yield n\n'
    '        print("restore", label)\n'
    '    for v in gen():\n'
    '        print(v)\n'
    '\n'
    '\n'
    'outer(7)\n'
)

SRC_ESCAPE = (
    'def outer(n):\n'
    '    label = "L"\n'
    '    def gen():\n'
    '        yield 0\n'
    '        yield n\n'
    '        print("restore", label)\n'
    '    return gen()\n'
    '\n'
    '\n'
    'def main():\n'
    '    for v in outer(7):\n'
    '        print(v)\n'
    '\n'
    '\n'
    'main()\n'
)

CASES = {'direct': SRC_DIRECT, 'escape': SRC_ESCAPE}


def run_case(name: str, src_text: str, tmp: str) -> str | None:
    """Return None on success, or a failure message."""
    src = os.path.join(tmp, f'nested_str_{name}.py')
    out = os.path.join(tmp, f'out_nested_str_{name}')
    with open(src, 'w', encoding='utf-8') as f:
        f.write(src_text)
    r = subprocess.run(
        [sys.executable, FIRE, 'build', '-o', out, src],
        cwd=HERE, capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S,
    )
    if r.returncode != 0:
        return (f'{name}: build refused\n'
                f'stderr: {(r.stderr or "")[-1200:]}')
    want = run_captured([sys.executable, src], 
                          text=True)
    if want.returncode != 0:
        return f'{name}: CPython could not run the reference program'
    run = run_captured([out],  text=True)
    if run.returncode != 0:
        return f'{name}: built binary failed (exit {run.returncode})'
    got = (run.stdout or '').strip().splitlines()
    expect = (want.stdout or '').strip().splitlines()
    if got != expect:
        return f'{name}: wrong output\n  got:  {got}\n  want: {expect}'
    return None


def main() -> int:
    failures = []
    with tempfile.TemporaryDirectory(dir=os.path.join(HERE, '.tmp')) as tmp:
        for name, text in CASES.items():
            msg = run_case(name, text, tmp)
            if msg:
                failures.append(msg)
    if failures:
        for m in failures:
            print('FAIL:', m)
        return 1
    print('PASS: nested generator reads an enclosing str local (direct and escape)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
