#!/usr/bin/env python3
"""A `**` spread whose keys are not strings is a TypeError in every engine.

CPython validates a `**` operand's keys before it binds anything: every key
must be a `str`, else `TypeError: keywords must be strings`. The interpreter
gets this for free (the mapping reaches the real Python callable), but the
compiled binder looked keys up by name and an integer key was simply a miss,
so `f(**{1: 2})` raised CPython's missing-argument TypeError and
`g(**{1: 2})` on a `**kwargs` callee merged the int key silently. This runs
each program through CPython, `fire.py run` and `fire.py --jit` and requires
all three outputs to agree, one line per program: the int-key required and
`**kwargs` shapes, a mixed str/int mapping, a bool key, a bytes key, and the
string-key control.

Run:  python3 test_dict_spread_nonstring_keys.py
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
    'int_key_required': ('''\
def f(a, b):
    return a + b
try:
    print(f(**{1: 2}))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: keywords must be strings"),
    'int_key_kwargs': ('''\
def g(**kw):
    return len(kw)
try:
    print(g(**{1: 2}))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: keywords must be strings"),
    'mixed_keys': ('''\
def f(a):
    return a
try:
    print(f(**{"a": 1, 1: 2}))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: keywords must be strings"),
    'bool_key': ('''\
def f(a):
    return a
try:
    print(f(**{True: 1}))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: keywords must be strings"),
    'bytes_key': ('''\
def f(a):
    return a
try:
    print(f(**{b"x": 1}))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: keywords must be strings"),
    'string_control': ('''\
def f(a, b):
    return a + b
print(f(**{"a": 1, "b": 2}))
''', "3"),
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
    workdir = tempfile.mkdtemp(prefix='dict_spread_nonstring_')
    failures = []
    try:
        for name, (source, expected) in PROGRAMS.items():
            paths = {}
            for ext in ('py', 'mojo'):
                path = os.path.join(workdir, name + '.' + ext)
                with open(path, 'w') as fh:
                    fh.write(source)
                paths[ext] = path
            for engine, make_argv in ENGINES.items():
                path = paths['py'] if engine == 'python3' else paths['mojo']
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
