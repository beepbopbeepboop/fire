#!/usr/bin/env python3
"""A `**` spread key that collides with a positional or an explicit keyword.

CPython raises `TypeError: f() got multiple values for keyword argument 'a'`
when the first binding was an explicit keyword and `... multiple values for
argument 'a'` when it was positional -- in both source orders, and also when
the callee has a `**kwargs` slot (the key must raise, not merge into `**kw`).
The interpreter used to let the explicit keyword overwrite the spread key
silently, and the compiled binder reported a parameter name as an unexpected
keyword (or merged it into `**kw`). Each program below catches the TypeError
and prints whether the CPython phrase is in `str(e)`; every engine must print
the same line, and exit 0. Three controls pin the neighbours: a key repeated
across two spreads still raises, a spread key naming no parameter still
raises the unexpected-keyword TypeError, and a clean spread still binds.

Run:  python3 test_dict_spread_duplicate_binding.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
TIMEOUT = 300

# Valid Mojo AND valid Python: one text per program, written as `.py` for
# CPython and as `.mojo` for `fire.py run` / `fire.py --jit`.
# name -> (program, the one line every engine must print)
PROGRAMS = {
    'explicit_kw_then_spread': (
        'def f(a):\n'
        '    return a\n'
        'try:\n'
        '    print(f(a=1, **{"a": 2}))\n'
        'except TypeError as e:\n'
        '    print("TypeError:", "multiple values for keyword argument \'a\'" in str(e))\n',
        'TypeError: True',
    ),
    'spread_then_explicit_kw': (
        'def f(a):\n'
        '    return a\n'
        'try:\n'
        '    print(f(**{"a": 2}, a=1))\n'
        'except TypeError as e:\n'
        '    print("TypeError:", "multiple values for keyword argument \'a\'" in str(e))\n',
        'TypeError: True',
    ),
    'positional_then_spread': (
        'def f(a):\n'
        '    return a\n'
        'try:\n'
        '    print(f(1, **{"a": 2}))\n'
        'except TypeError as e:\n'
        '    print("TypeError:", "multiple values for argument \'a\'" in str(e))\n',
        'TypeError: True',
    ),
    'positional_spread_kwargs_callee': (
        'def m(a, **kw):\n'
        '    return a + len(kw)\n'
        'try:\n'
        '    print(m(1, **{"a": 2}))\n'
        'except TypeError as e:\n'
        '    print("TypeError:", "multiple values for argument \'a\'" in str(e))\n',
        'TypeError: True',
    ),
    'duplicate_key_across_spreads': (
        'def f(a):\n'
        '    return a\n'
        'try:\n'
        '    print(f(**{"a": 1}, **{"a": 2}))\n'
        'except TypeError as e:\n'
        '    print("TypeError:", "multiple values for keyword argument \'a\'" in str(e))\n',
        'TypeError: True',
    ),
    'unknown_spread_key': (
        'def f(a):\n'
        '    return a\n'
        'try:\n'
        '    print(f(**{"a": 1, "zz": 2}))\n'
        'except TypeError as e:\n'
        '    print("TypeError:", "unexpected keyword argument \'zz\'" in str(e))\n',
        'TypeError: True',
    ),
    'clean_spread_binds': (
        'def f(a):\n'
        '    return a\n'
        'print(f(**{"a": 2}))\n',
        '2',
    ),
    # The same collision as a bare (value-discarding) statement call: the
    # statement-level twin path binds spreads through the same binder.
    'bare_statement_positional_collision': (
        'def f(a):\n'
        '    print(a)\n'
        'try:\n'
        '    f(1, **{"a": 2})\n'
        'except TypeError as e:\n'
        '    print("TypeError:", "multiple values for argument \'a\'" in str(e))\n',
        'TypeError: True',
    ),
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
    workdir = tempfile.mkdtemp(prefix='dict_spread_duplicate_')
    failures = []
    try:
        for name, (source, expected) in PROGRAMS.items():
            for engine, make_argv in ENGINES.items():
                ext = '.py' if engine == 'python3' else '.mojo'
                path = os.path.join(workdir, name + ext)
                with open(path, 'w') as fh:
                    fh.write(source)
                rc, out, err = run_engine(make_argv(path))
                label = f'{name} / {engine}'
                if rc == 0 and out == expected:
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
