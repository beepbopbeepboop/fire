#!/usr/bin/env python3
"""Regression: re.sub's replacement-STRING form honours `count` and expands
backreferences (`\\1`, `\\g<1>`) like CPython.

Before the fix the module form (`re.sub(pat, repl_str, src)`) routed through
the static-table / POSIX string arms, which copied the template verbatim and
ignored `count`; only the callback form and `pat.sub(...)` went through the
run-time handle path (`_re_sub`) that does both.

Every case is a whole PROGRAM run twice — compiled through the GIMPLE
backend, and by CPython on the same text — and stdout AND exit status must
agree.

Run:  python3 test_re_sub_string_form_count_backrefs.py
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

def main():
    r = re.compile(r'(\w)')
    print(r.sub(r'\1\1', 'ab'))               # handle path
    print(re.sub(r'(\w)', r'\1\1', 'ab'))     # module form
    print(re.sub(r'[0-9]+', '#', 'a1b22c333', 2))   # module form + count
    print(r.sub('#', 'a1b22c333', 2))         # handle path + count
    # keyword spelling of count
    print(re.sub(r'[0-9]+', '#', 'a1b22c333', count=2))
    # backreference with \g<name>
    print(re.sub(r'(?P<x>\w)', r'\g<x>\g<x>', 'ab'))
    # module form with a compiled-pattern handle spelling is unchanged
    pat = re.compile(r'(\w)')
    print(pat.sub(r'\1\1', 'ab'))

main()
'''

_PASS = 0
_FAIL = 0


def _run_compiled(src, tag):
    c = compile_to_gimple(src, filename=tag + '.py')
    tmp = tempfile.mkdtemp(prefix='resub_str_')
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
    got, why = _run_compiled(PROGRAM, 're_sub_string_form')
    if why:
        print('FAIL  build: ' + why)
        _FAIL += 1
    elif got != (py.returncode, py.stdout):
        print('FAIL  compiled %r != CPython %r' % (got, (py.returncode, py.stdout)))
        _FAIL += 1
    else:
        print('PASS  re.sub string form honours count and backreferences')
        _PASS += 1
    print('Results: %d passed, %d failed' % (_PASS, _FAIL))
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())

