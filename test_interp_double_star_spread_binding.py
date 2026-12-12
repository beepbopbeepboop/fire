#!/usr/bin/env python3
"""The interpreter's call-site `**` spread raises CPython's TypeErrors.

CPython refuses a `**` operand that is not a mapping with
`TypeError: Value after ** must be a mapping, not <type>`, and refuses a key
that two spreads both carry with `TypeError: ... got multiple values for
keyword argument 'a'`. The interpreter used to hand the operand straight to
`dict.update`: a string iterated its characters and raised ValueError, a list
raised "object is not iterable", and a duplicate key merged last-wins. Each
program below catches the TypeError and prints one line; every engine must
print the same line, and exit 0.

The multiple-values message is compared by substring, not verbatim, because
CPython qualifies it with the function's module and name (`__main__.add3()`),
which differs across versions; the other lines are compared exactly.

Run:  python3 test_interp_double_star_spread_binding.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
TIMEOUT = 300

# Valid Mojo AND valid Python: one text per program, written as `.mojo` for
# `fire.py run` and as `.py` for `python3`.
HEAD = 'def add3(a, b, c):\n    return a + b + c\n'

# name -> (program body, the one line every engine must print)
PROGRAMS = {
    'str_operand': (
        'try:\n'
        '    print(add3(**"ab"))\n'
        'except TypeError as e:\n'
        '    print("TypeError:", e)\n',
        'TypeError: Value after ** must be a mapping, not str',
    ),
    'list_operand': (
        'try:\n'
        '    print(add3(**[1, 2]))\n'
        'except TypeError as e:\n'
        '    print("TypeError:", e)\n',
        'TypeError: Value after ** must be a mapping, not list',
    ),
    'none_operand': (
        'try:\n'
        '    print(add3(**None))\n'
        'except TypeError as e:\n'
        '    print("TypeError:", e)\n',
        'TypeError: Value after ** must be a mapping, not NoneType',
    ),
    'duplicate_key_across_spreads': (
        'try:\n'
        '    print(add3(**{"a": 1, "b": 2}, **{"a": 9, "c": 3}))\n'
        'except TypeError as e:\n'
        '    print("TypeError:", "multiple values for keyword argument \'a\'" in str(e))\n',
        'TypeError: True',
    ),
}

ENGINES = {
    'python3': lambda path: [sys.executable, path],
    'fire run': lambda path: [sys.executable, FIRE, 'run', path],
}


def run_engine(argv):
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def main():
    # TMPDIR is the worktree's git-ignored .tmp; mkdtemp honours it.
    workdir = tempfile.mkdtemp(prefix='interp_double_star_')
    failures = []
    try:
        for name, (body, expected) in PROGRAMS.items():
            source = HEAD + body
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
