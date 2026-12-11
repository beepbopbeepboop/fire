#!/usr/bin/env python3
"""A plain call that omits a required positional parameter is a TypeError.

CPython raises `TypeError: f() missing 1 required positional argument: 'a'`
for `f()` against `def f(a)`, and the same shape with two names as
`missing 2 required positional arguments: 'a' and 'b'`. The interpreter
raised; the compiled path (`fire.py --jit`) bound the typed zero for the
missing slot and printed `0`, exit 0. The spread form (`f(**{})`) is covered
by test_dict_spread_missing_required.py; this is the plain-call shape it
leaves alone.

Each program runs through CPython, `fire.py run` and `fire.py --jit`, and all
three must print the same single line. The controls pin the shapes that must
NOT raise: a parameter with a default, a parameter supplied positionally, a
parameter supplied by keyword, and a missing parameter in a callee that also
takes `*args`, where the required leading parameter is still missing.

Run:  python3 test_plain_call_missing_required.py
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
    'one_missing': ('''\
def f(a):
    return a
try:
    print(f())
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: f() missing 1 required positional argument: 'a'"),
    'two_missing': ('''\
def f(a, b):
    return a
try:
    print(f())
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: f() missing 2 required positional arguments: 'a' and 'b'"),
    'second_missing': ('''\
def f(a, b):
    return a
try:
    print(f(1))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: f() missing 1 required positional argument: 'b'"),
    'star_args_missing': ('''\
def f(a, *rest):
    return a
try:
    print(f())
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: f() missing 1 required positional argument: 'a'"),
    'default_absent': ('''\
def f(a, b=5):
    return a + b
print(f(1))
''', '6'),
    'positional_supplied': ('''\
def f(a):
    return a
print(f(7))
''', '7'),
    'keyword_supplied': ('''\
def f(a, b):
    return a * 10 + b
print(f(b=2, a=1))
''', '12'),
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
    workdir = tempfile.mkdtemp(prefix='plain_call_missing_')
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
