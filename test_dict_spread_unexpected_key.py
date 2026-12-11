#!/usr/bin/env python3
"""An unexpected keyword argument is a TypeError in every engine.

CPython raises `TypeError: f() got an unexpected keyword argument 'zz'` for
both the explicit spelling `f(a=1, zz=2)` and the spread spelling
`f(**{"a": 1, "zz": 2})`. The interpreter used to ignore the extra keyword in
both spellings, and the compiled path ignored it for the spread spelling (its
explicit spelling was already refused at compile time). This runs each program
through CPython, `fire.py run` and `fire.py --jit` and requires all six outputs
to be the same single line.

Run:  python3 test_dict_spread_unexpected_key.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
TIMEOUT = 300
EXPECTED = "TypeError: f() got an unexpected keyword argument 'zz'"

# Valid Mojo AND valid Python: one text per program, written under both
# extensions so `fire.py run` and `python3` each see a file they accept.
PROGRAMS = {
    'explicit': '''\
def f(a):
    return a
try:
    print(f(a=1, zz=2))
except TypeError as e:
    print("TypeError:", e)
''',
    'spread': '''\
def f(a):
    return a
d = {"a": 1, "zz": 2}
try:
    print(f(**d))
except TypeError as e:
    print("TypeError:", e)
''',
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
    workdir = tempfile.mkdtemp(prefix='dict_spread_unexpected_')
    failures = []
    try:
        for name, source in PROGRAMS.items():
            path = os.path.join(workdir, name + '.mojo')
            with open(path, 'w') as fh:
                fh.write(source)
            for engine, make_argv in ENGINES.items():
                rc, out, err = run_engine(make_argv(path))
                ok = rc == 0 and out == EXPECTED
                label = f'{name} / {engine}'
                if ok:
                    print(f'PASS {label}')
                else:
                    print(f'FAIL {label}: exit {rc}, stdout {out!r}')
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
