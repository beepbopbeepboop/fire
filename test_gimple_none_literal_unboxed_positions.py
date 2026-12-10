#!/usr/bin/env python3
"""Regression: a None value in a return / argument / container / global slot is the None box.

bugs/CODEGEN_none_literal_unboxed_positions (2026-12-09): the compiled path
boxed a None literal in assignment, call-argument and dict-literal positions,
but not in a direct `return`, a tuple-literal slot or a list-literal element,
where it became the bare word 0 or a raw address. Two more shapes fell out of
the same root: a TOPLEVEL name holding a box was stored into its module-global
field while a stray local of the same name shadowed every later read, so
`print(x)` and `x is None` read the uninitialised local.

The program below sweeps each position and prints it beside an `is None`
test. Not covered here, and left in the bug doc: a FUNCTION body reading a
toplevel box global (functions are lowered before the toplevel body), and a
function-local name that shares a toplevel global's name.

It must build with `fire.py build`, run, and print exactly what CPython
prints. The output is compared line for line, so a position that prints 0, a
raw address, or the wrong `is None` answer fails the test.

Run: `python3 test_gimple_none_literal_unboxed_positions.py`   (~2 min cold, < 1 GB)
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)

PROGRAM = r'''
def f():
    return None


def g():
    x = None
    return x


def p(v):
    print(v)


def local_scope():
    a = [None][0]
    b = (1, None)[1]
    print(a)
    print(b)
    print(a is None, b is None)


print(f())
print(f() is None)
print(g())
print(g() is None)
p(None)
tx = [None][0]
print(tx)
print(tx is None)
d = {"a": None}
print(d["a"])
t = (1, None)[1]
print(t)
print(t is None)
print(None)
local_scope()
'''


def main() -> int:
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        src = os.path.join(tmp, 'none_literal_positions.py')
        with open(src, 'w') as fh:
            fh.write(PROGRAM)

        ref = subprocess.run([sys.executable, '-I', src], capture_output=True, text=True,
                             timeout=120)
        if ref.returncode != 0:
            print(f'FAIL  test_gimple_none_literal_unboxed_positions  CPython exit '
                  f'{ref.returncode}: {ref.stderr[:500]}')
            return 1

        exe = os.path.join(tmp, 'none-literal-positions-bin')
        build = subprocess.run(
            [sys.executable, os.path.join(HERE, 'tools', 'memslot.py'), '--gb', '8',
             '--label', 'none-literal-positions-build', '--',
             sys.executable, os.path.join(HERE, 'fire.py'), 'build', '-o', exe, src],
            capture_output=True, text=True, cwd=HERE, timeout=600)
        if build.returncode != 0 or any('error:' in ln for ln in (build.stdout + build.stderr).splitlines()):
            print(f'FAIL  test_gimple_none_literal_unboxed_positions  build exit '
                  f'{build.returncode}: {(build.stdout + build.stderr)[:500]!r}')
            return 1

        got = subprocess.run([exe], capture_output=True, text=True, timeout=60)
        if got.returncode != 0:
            print(f'FAIL  test_gimple_none_literal_unboxed_positions  binary exit '
                  f'{got.returncode}: {(got.stdout + got.stderr)[:500]!r}')
            return 1
        if got.stdout != ref.stdout:
            print('FAIL  test_gimple_none_literal_unboxed_positions  binary output differs '
                  'from CPython:\n'
                  f'  cpython: {ref.stdout!r}\n  binary:  {got.stdout!r}')
            return 1

        print('PASS  None in return / argument / container / global positions is the None box')
        return 0
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
