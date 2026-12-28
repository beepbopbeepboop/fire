#!/usr/bin/env python3
"""Regression: a nested-def callee's return facts reach its call site.

A nested def returning None-or-int (or a plain int) must mark its call
result exactly like a top-level callee of the same shape, so `v is None`
agrees with CPython. Before the fix the facts channels were keyed by the
lifted symbol on the recorder side and by the local name (or top-level
scan) on the call site, so a nested call was unmarked: an integer 0 read
as None and a None read as not-None.

Run:  python3 test_codegen_nested_def_callee_return_facts.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc
from gimple_codegen import compile_to_gimple

RUNTIME = os.path.join(HERE, 'runtime')

PROGRAM = r'''
def main():
    def pick_none_or_int(n):
        if n:
            return None
        return 0

    w = pick_none_or_int(1)
    print(9 if w is None else 8)
    z = pick_none_or_int(0)
    print(9 if z is None else 8)

    def pick_int(n):
        if n > 0:
            return 0
        return 1

    v = pick_int(1)
    print(9 if v is None else 8)
    u = pick_int(0)
    print(9 if u is None else 8)

main()
'''

_PASS = 0
_FAIL = 0


def _run_compiled(src, tag):
    tmp = tempfile.mkdtemp(prefix='nested_def_ret_')
    src_path = os.path.join(tmp, tag + '.mojo')
    with open(src_path, 'w') as f:
        f.write(src)
    c = compile_to_gimple(src, filename=src_path)
    cfile = os.path.join(tmp, 't.c')
    exe = os.path.join(tmp, 't')
    with open(cfile, 'w') as f:
        f.write(c)
    r = subprocess.run([find_gcc(), '-fgimple', '-I' + RUNTIME, '-o', exe,
                        cfile, os.path.join(RUNTIME, 'fire_runtime.c')],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None, 'gcc failed: ' + r.stderr[-400:]
    p = subprocess.run([exe], capture_output=True, text=True, cwd=tmp)
    return (p.returncode, p.stdout), ''


def main():
    global _PASS, _FAIL
    py = subprocess.run([sys.executable, '-c', PROGRAM.replace('.mojo', '.py')],
                        capture_output=True, text=True)
    # CPython reference on the same text (it is valid Python too).
    tmp = tempfile.mkdtemp(prefix='nested_def_ret_py_')
    src_path = os.path.join(tmp, 't.py')
    with open(src_path, 'w') as f:
        f.write(PROGRAM)
    py = subprocess.run([sys.executable, src_path], capture_output=True, text=True, cwd=tmp)
    if py.returncode != 0:
        print('FAIL  the CPython reference itself failed: ' + py.stderr[-300:])
        return 1
    got, why = _run_compiled(PROGRAM, 'nested_def_ret')
    if why:
        print('FAIL  build: ' + why)
        _FAIL += 1
    elif got != (py.returncode, py.stdout):
        print('FAIL  compiled %r != CPython %r' % (got, (py.returncode, py.stdout)))
        _FAIL += 1
    else:
        print('PASS  nested-def callee return facts reach the call site')
        _PASS += 1
    print('Results: %d passed, %d failed' % (_PASS, _FAIL))
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())