#!/usr/bin/env python3
"""Regression: a call result PROVEN to be a plain integer is never None —
its returned 0 does not read as None.

`v = pick(1); if v is None:` compared the word with
`mojo_box_word(mojo_box_none())` — i.e. `== 0` — when the callee carried no
fact about its returns, so a function returning the integer 0 answered
`is None` True (CPython 2, compiled 3;
bugs/CODEGEN_selfhost_workarounds_hide_compiler_gaps item 5). The
`is None` fold answers a constant only for a word with POSITIVE plain-integer
evidence, and a call result had none: the annotation evidence was read at the
COMPARISON (which a local bound from the call never reaches), and the
maybe-none channel only records callees that DO return None.

The fix records the callee's own body as the evidence (`_callee_returns_plain_int`):
every return arm a plain-int expression, no bare `return`, no fall-through
off the end — or a declared scalar-int annotation with a body that never
says None. The call site then marks the result, the mark travels to the
local through the assignment, and the existing fold answers.

Every case is a whole PROGRAM run twice — compiled through the GIMPLE
backend, and by CPython on the same text — and stdout AND exit status must
agree. Before the fix every `is None` test on an int-only callee's result
answered True, so every assertion below FAILED here.

Run:  python3 test_none_or_int_plain_int_return.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc  # noqa: E402
from gimple_codegen import compile_to_gimple  # noqa: E402

RUNTIME = os.path.join(HERE, 'runtime')

# Same-module shapes: the doc's repro (a callee whose arms are int literals),
# a ternary, a return inside a loop, a DECLARED `-> Int` callee, and a
# forwarder (the proof recurses through the call).
PROGRAM = r'''
def pick_no_none(n):
    if n > 0:
        return 0
    return 1

def pick_ternary(n):
    return 0 if n else 1

def pick_loop(n):
    i = 0
    while i < 1:
        return 0
        i = i + 1
    return 1

def pick_annotated(n) -> Int:
    if n > 0:
        return 0
    return 1

def inner(n):
    return 0

def pick_forward(n):
    return inner(n)

def report_a():
    v = pick_no_none(1)
    if v is None:
        return 3
    return 2

def main():
    print(report_a())
    v = pick_ternary(1)
    print(9 if v is None else 8)
    v = pick_loop(1)
    print(9 if v is None else 8)
    v = pick_annotated(1)
    print(9 if v is None else 8)
    v = pick_forward(1)
    print(9 if v is None else 8)
    # The None side still reads as None: a callee that CAN return None is
    # marked maybe-none, and the kind read answers both arms.
    w = pick_no_none(0)
    print(9 if w is None else 8)
    x = None
    print(9 if x is None else 8)

main()
'''

HELPER = '''
def pick_imported(n):
    if n > 0:
        return 0
    return 1
'''

PROGRAM_IMPORT = '''
from _plain_int_return_helper import pick_imported

def main():
    v = pick_imported(1)
    if v is None:
        print(9)
    else:
        print(8)

main()
'''

_PASS = 0
_FAIL = 0


def _run_compiled(src, tag, do_imports=False, extra_files=None):
    tmp = tempfile.mkdtemp(prefix='plain_int_')
    for name, body in (extra_files or {}).items():
        with open(os.path.join(tmp, name), 'w') as f:
            f.write(body)
    src_path = os.path.join(tmp, tag + '.py')
    with open(src_path, 'w') as f:
        f.write(src)
    c = compile_to_gimple(src, do_imports=do_imports, filename=src_path)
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


def _cpython(src, tmp, tag, extra_files=None):
    for name, body in (extra_files or {}).items():
        with open(os.path.join(tmp, name), 'w') as f:
            f.write(body)
    src_path = os.path.join(tmp, tag + '.py')
    with open(src_path, 'w') as f:
        f.write(src)
    return subprocess.run([sys.executable, src_path], capture_output=True,
                          text=True, cwd=tmp)


def main():
    global _PASS, _FAIL
    # Case 1: same-module callees.
    py = subprocess.run([sys.executable, '-c', PROGRAM], capture_output=True,
                        text=True)
    if py.returncode != 0:
        print('FAIL  the CPython reference itself failed: ' + py.stderr[-300:])
        return 1
    got, why = _run_compiled(PROGRAM, 'plain_int_same')
    if why:
        print('FAIL  build: ' + why)
        _FAIL += 1
    elif got != (py.returncode, py.stdout):
        print('FAIL  compiled %r != CPython %r' % (got, (py.returncode, py.stdout)))
        _FAIL += 1
    else:
        print('PASS  an int-only callee\'s 0 is not None (5 callee shapes)')
        _PASS += 1
    # Case 2: the same proof through an IMPORT (do_imports inlines it).
    tmp = tempfile.mkdtemp(prefix='plain_int_imp_')
    py2 = _cpython(PROGRAM_IMPORT, tmp, 'plain_int_imported',
                   {'_plain_int_return_helper.py': HELPER})
    if py2.returncode != 0:
        print('FAIL  the CPython reference itself failed: ' + py2.stderr[-300:])
        return 1
    got2, why2 = _run_compiled(PROGRAM_IMPORT, 'plain_int_imported',
                               do_imports=True,
                               extra_files={'_plain_int_return_helper.py': HELPER})
    if why2:
        print('FAIL  build: ' + why2)
        _FAIL += 1
    elif got2 != (py2.returncode, py2.stdout):
        print('FAIL  compiled %r != CPython %r' % (got2, (py2.returncode, py2.stdout)))
        _FAIL += 1
    else:
        print('PASS  an int-only IMPORTED callee\'s 0 is not None')
        _PASS += 1
    print('Results: %d passed, %d failed' % (_PASS, _FAIL))
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())