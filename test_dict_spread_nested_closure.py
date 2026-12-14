#!/usr/bin/env python3
"""A `**dict` spread into a NESTED function binds by name, in every engine.

A call to a nested (`def`-inside-`def`) function went through the closure
call path, which built its arguments positionally: the `**` argument lowered
to the spread dict itself and landed in parameter 0, so `inner(**d)` printed
a heap address where CPython prints `1|3`-style sums. The closure call path
now hands the spread to the same by-name binder the free-function path uses
(the env argument still leads a capturing closure's call, after its own
parameters are bound). A `*xs` spread into a fixed-arity nested callee is
packed and expanded the same way, so the star control below agrees too
(it printed a heap address on the compiled path before).

Each program is written as both `.py` and `.mojo` and run through CPython,
`fire.py run` and `fire.py --jit`; all three stdout+rc must agree (and match
the stated line). The last program pins the sibling-closure path: a call
from inside one lifted closure to another, which the same helper covers.

Run:  python3 test_dict_spread_nested_closure.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
TIMEOUT = 300

PROGRAMS = {
    'spread_only': ('''\
def outer():
    def inner(a, b):
        return a + b
    d = {"a": 1, "b": 2}
    return inner(**d)
print(outer())
''', '3'),
    'positional_beside_spread_default': ('''\
def outer():
    def inner(a, b, c=10):
        return a + b + c
    return inner(1, **{"b": 2})
print(outer())
''', '13'),
    'capturing_closure': ('''\
def outer():
    k = 100
    def inner(a, b):
        return a + b + k
    return inner(**{"a": 1, "b": 2})
print(outer())
''', '103'),
    'kwargs_slot': ('''\
def outer():
    def inner(a, **kw):
        return a + len(kw)
    return inner(**{"a": 1, "z": 9})
print(outer())
''', '2'),
    'control_kwargs': ('''\
def outer():
    def inner(a, b):
        return a + b
    return inner(1, b=2)
print(outer())
''', '3'),
    'control_star': ('''\
def outer():
    def inner(a, b):
        return a + b
    xs = [1]
    return inner(*xs, b=2)
print(outer())
''', '3'),
    'sibling_spread': ('''\
def outer():
    def inner(a, b):
        return a + b
    def caller():
        return inner(**{"a": 1, "b": 2})
    return caller()
print(outer())
''', '3'),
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
    workdir = tempfile.mkdtemp(prefix='dict_spread_nested_closure_')
    failures = []
    total = 0
    try:
        for name, (source, expected) in PROGRAMS.items():
            py_path = os.path.join(workdir, name + '.py')
            mojo_path = os.path.join(workdir, name + '.mojo')
            for path in (py_path, mojo_path):
                with open(path, 'w') as fh:
                    fh.write(source)
            results = {}
            for engine, make_argv in ENGINES.items():
                path = py_path if engine == 'python3' else mojo_path
                rc, out, err = run_engine(make_argv(path))
                results[engine] = (rc, out)
                total += 1
                label = f'{name} / {engine}'
                if rc == 0 and out == expected:
                    print(f'PASS {label}')
                else:
                    print(f'FAIL {label}: exit {rc}, stdout {out!r}, '
                          f'expected {expected!r}')
                    if err:
                        print(f'  stderr: {err}')
                    failures.append(label)
            agree = len(set(results.values())) == 1
            if not agree:
                print(f'FAIL {name}: engines disagree: {results}')
                failures.append(f'{name} / agreement')
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    print(f'{total - len(failures)}/{total} engine outputs agree')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
