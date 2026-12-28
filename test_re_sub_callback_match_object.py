#!/usr/bin/env python3
"""Regression: a compiled `re.sub` CALLBACK receives the MATCH object.

CPython calls `repl(match)`; the compiled path used to call the callback
with the matched TEXT (the static-table/POSIX arms' `callback(env, matched)`
ABI) — and a bare top-level `def` generates a ONE-parameter function, so the
runtime's two-argument call landed the env word (0) in the callback's
parameter: `m.group(1)` raised `AttributeError: group`, and a capturing
lambda's `m` was the matched text instead of the match.

The fix routes the callback form through the run-time pattern handle
(`mojo_re_compile` + `mojo_re_call` -> `_re_sub`), the one entry
`pat.sub(cb, subj)` already takes: a real `MojoReMatch` per match, invoked
through `mojo_fnptr_call_1` — the convention that fits a bare fnptr, a
bound method and a vararg wrap alike.

Every case is a whole PROGRAM run twice — compiled through the GIMPLE
backend, and by CPython on the same text — and stdout AND exit status must
agree. Before the fix the first case died with `AttributeError: group`
(exit 1), so each of these shapes FAILED here.

Run:  python3 test_re_sub_callback_match_object.py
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

PROGRAM = r'''
import re

text = 'hello world foo'

def up(m):
    return m.group(1).upper()

def zero(m):
    return m.group(0) + '!'

def spanned(m):
    return str(m.start()) + '-' + str(m.end())

def main():
    # A bare top-level def callback: the shape that raised AttributeError.
    print(re.sub(r'(\w+)\s+(\w+)', up, text))
    print(re.sub(r'\w+', zero, text))
    print(re.sub(r'world', spanned, text))
    # An inline lambda (non-capturing).
    print(re.sub(r'\w+', lambda m: m.group(0).upper(), text))
    # A capturing lambda (a bound method: the runtime unpacks it).
    pre = 'X'
    print(re.sub(r'\w+', lambda m: pre + m.group(0), text))
    # A nested def used as the callback.
    def nested(m):
        return '<' + m.group(0) + '>'
    print(re.sub(r'foo', nested, text))
    # The count argument rides through the same word packing.
    print(re.sub(r'\w+', zero, text, 2))
    # A pattern POSIX regcomp cannot compile (lookahead): the old POSIX
    # fallback silently returned the input unchanged.
    print(re.sub(r'\w+(?=\s)', zero, text))
    # The compiled-pattern-handle spelling (unchanged path, same answer).
    r = re.compile(r'(\w+)')
    print(r.sub(zero, text))

main()
'''

_PASS = 0
_FAIL = 0


def _run_compiled(src, tag):
    c = compile_to_gimple(src, filename=tag + '.py')
    tmp = tempfile.mkdtemp(prefix='resub_cb_')
    cfile = os.path.join(tmp, 't.c')
    exe = os.path.join(tmp, 't')
    with open(cfile, 'w') as f:
        f.write(c)
    r = subprocess.run([find_gcc(), '-fgimple', '-I' + RUNTIME, '-o', exe,
                        cfile, os.path.join(RUNTIME, 'fire_runtime.c')],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None, 'gcc failed: ' + r.stderr[-400:]
    p = subprocess.run([exe], capture_output=True, text=True)
    return (p.returncode, p.stdout), ''


def main():
    global _PASS, _FAIL
    py = subprocess.run([sys.executable, '-c', PROGRAM], capture_output=True,
                        text=True)
    if py.returncode != 0:
        print('FAIL  the CPython reference itself failed: ' + py.stderr[-300:])
        return 1
    got, why = _run_compiled(PROGRAM, 're_sub_callback')
    if why:
        print('FAIL  build: ' + why)
        _FAIL += 1
    elif got != (py.returncode, py.stdout):
        print('FAIL  compiled %r != CPython %r' % (got, (py.returncode, py.stdout)))
        _FAIL += 1
    else:
        print('PASS  re.sub callback receives the match object (9 shapes)')
        _PASS += 1
    print('Results: %d passed, %d failed' % (_PASS, _FAIL))
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())