#!/usr/bin/env python3
"""Regression: re.sub with a CALLBACK and a RUNTIME-KNOWN pattern must use
the full regex engine, not the POSIX fallback.

Item 8 of CODEGEN_selfhost_workarounds_hide_compiler_gaps: before the
item-1 fix the callback form went through the POSIX `mojo_re_sub_fn` when
the pattern was not a compile-time constant, so `\b` and lookarounds were
silently mishandled (POSIX ERE has no word-boundary / lookaround syntax).
The item-1 fix routes every callback form through the run-time pattern
handle (`mojo_re_compile` + `mojo_re_call` -> `_re_sub`), which uses the
full fire_re_engine, so a runtime-known pattern is no longer a problem.

The pattern is passed as a function argument so constant folding cannot
reduce it to a literal.

Run:  python3 test_re_sub_callback_runtime_pattern.py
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

def upper_match(m):
    return m.group(0).upper()

def do_sub(pat, text):
    return re.sub(pat, upper_match, text)

def do_sub_count(pat, text, n):
    return re.sub(pat, upper_match, text, n)

def main():
    # \b word boundary: POSIX ERE does not treat \b as a word boundary.
    print(do_sub(r'\bfoo\b', 'foo bar foo foobar'))
    # Lookahead: not supported by POSIX ERE at all.
    print(do_sub(r'foo(?= bar)', 'foo bar foo baz'))
    # Lookbehind.
    print(do_sub(r'(?<=foo )bar', 'foo bar foo baz'))
    # A runtime-built pattern (concatenation) - definitely not a literal at
    # the call site inside do_sub.
    boundary = r'\b'
    print(do_sub(boundary + 'foo' + boundary, 'foo bar foo'))
    # count argument still works on the runtime-pattern path.
    print(do_sub_count(r'\bfoo\b', 'foo bar foo foo', 2))

main()
'''

_PASS = 0
_FAIL = 0


def _run_compiled(src, tag):
    c = compile_to_gimple(src, filename=tag + '.py')
    tmp = tempfile.mkdtemp(prefix='resub_rtpat_')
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
    got, why = _run_compiled(PROGRAM, 're_sub_rtpat')
    if why:
        print('FAIL  build: ' + why)
        _FAIL += 1
    elif got != (py.returncode, py.stdout):
        print('FAIL  compiled %r != CPython %r' % (got, (py.returncode, py.stdout)))
        _FAIL += 1
    else:
        print('PASS  re.sub callback + runtime-known pattern uses full engine (5 shapes)')
        _PASS += 1
    print('Results: %d passed, %d failed' % (_PASS, _FAIL))
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
