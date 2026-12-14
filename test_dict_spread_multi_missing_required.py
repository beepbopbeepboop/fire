#!/usr/bin/env python3
"""A `**dict` spread that omits several required parameters names them all.

CPython lists every required parameter the call left out, with plural
wording and CPython's joining (`'a' and 'b'`, `'a', 'b', and 'c'`):

    f() missing 2 required positional arguments: 'a' and 'b'
    f() missing 2 required keyword-only arguments: 'a' and 'b'

and when both kinds are missing it reports the positional group only.
This runs each program through CPython, `fire.py run` and `fire.py --jit`
and requires all three stdout+rc to agree, one line per program: the
three multi-missing shapes, the two controls (mixed positional-wins and
singular wording), and a shape with one name supplied by the spread and
two missing (proving the listing is of the still-missing names only).

Run:  python3 test_dict_spread_multi_missing_required.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
TIMEOUT = 300

# Valid Mojo AND valid Python: one text per program, written under both
# extensions so `fire.py run` and `python3` each see a file they accept.
PROGRAMS = {
    'positional_two_missing': ('''\
def f(a, b):
    return a + b
try:
    print(f(**{}))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: f() missing 2 required positional arguments: 'a' and 'b'"),
    'positional_three_missing': ('''\
def f(a, b, c):
    return a + b + c
try:
    print(f(**{}))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: f() missing 3 required positional arguments: 'a', 'b', and 'c'"),
    'kwonly_two_missing': ('''\
def f(*, a, b):
    return a + b
try:
    print(f(**{}))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: f() missing 2 required keyword-only arguments: 'a' and 'b'"),
    'mixed_positional_wins': ('''\
def f(a, *, b):
    return a + b
try:
    print(f(**{}))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: f() missing 1 required positional argument: 'a'"),
    'singular_positional': ('''\
def f(a):
    return a
try:
    print(f(**{}))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: f() missing 1 required positional argument: 'a'"),
    'one_supplied_two_missing': ('''\
def f(a, b, c):
    return a + b + c
try:
    print(f(**{"a": 1}))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: f() missing 2 required positional arguments: 'b' and 'c'"),
}

ENGINES = {
    'python3': lambda path: [sys.executable, path],
    'fire run': lambda path: [sys.executable, FIRE, 'run', path],
    'fire --jit': lambda path: [sys.executable, FIRE, '--jit', path],
}


def run_engine(argv):
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def main():
    # TMPDIR is the worktree's git-ignored .tmp; mkdtemp honours it.
    workdir = tempfile.mkdtemp(prefix='dict_spread_multi_missing_')
    failures = []
    try:
        for name, (source, expected) in PROGRAMS.items():
            path = os.path.join(workdir, name + '.mojo')
            with open(path, 'w') as fh:
                fh.write(source)
            for engine, make_argv in ENGINES.items():
                rc, out, err = run_engine(make_argv(path))
                ok = rc == 0 and out == expected
                label = f'{name} / {engine}'
                if ok:
                    print(f'PASS {label}')
                else:
                    print(f'FAIL {label}: exit {rc}, stdout {out!r}, '
                          f'expected {expected!r}')
                    if err:
                        print(f'  stderr: {err}')
                    failures.append(label)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    total = len(PROGRAMS) * len(ENGINES)
    print(f'{total - len(failures)}/{total} engine outputs agree')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
