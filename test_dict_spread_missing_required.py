#!/usr/bin/env python3
"""A `**dict` spread that omits a required parameter is a TypeError everywhere.

CPython raises `TypeError: f() missing 1 required positional argument: 'a'`
(and `missing 1 required keyword-only argument: 'a'` after a bare `*`) when
`f(**{})` supplies no `a`. The interpreter already raised (with its own
shorter wording); the compiled path bound the typed zero instead and printed
`0`, exit 0. This runs each program through CPython, `fire.py run` and
`fire.py --jit` and requires all three outputs to be the same single line —
for the two missing-required shapes, the defaulted shape (a parameter WITH a
default still takes it when the dict omits it), and the present shapes (the
pop still binds when the dict carries the name).

Run:  python3 test_dict_spread_missing_required.py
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
    'positional_missing': ('''\
def f(a):
    return a
d = {}
try:
    print(f(**d))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: f() missing 1 required positional argument: 'a'"),
    'kwonly_missing': ('''\
def g(*, a):
    return a
d = {}
try:
    print(g(**d))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: g() missing 1 required keyword-only argument: 'a'"),
    'default_absent': ('''\
def f(a=5):
    return a
d = {}
print(f(**d))
''', '5'),
    'positional_present': ('''\
def f(a):
    return a
d = {"a": 3}
print(f(**d))
''', '3'),
    'kwonly_present': ('''\
def g(*, a):
    return a
d = {"a": 4}
print(g(**d))
''', '4'),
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
    workdir = tempfile.mkdtemp(prefix='dict_spread_missing_')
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
