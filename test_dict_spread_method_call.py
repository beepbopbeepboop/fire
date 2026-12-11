#!/usr/bin/env python3
"""A `**dict` spread on a METHOD call binds by parameter name, in every engine.

`c.m(**d)` must bind `m`'s parameters from `d` by name, exactly as the
free-function call `f(**d)` does (test_dict_spread_missing_required.py). The
compiled path lowered the spread pair as an ordinary positional argument, so
the dict word landed in the first parameter slot after the receiver: `c.m(**d)`
printed a heap address, and a spread that omitted a required parameter printed
one instead of raising.

Each program runs through `fire.py run` (the interpreter) and `fire.py --jit`
(the compiled path); both must print the same single line. The struct syntax
is Mojo-only, so there is no CPython leg. The TypeError wording is the one the
project's free-function binder uses (`m() missing ...`, bare method name).

Shapes: present, missing positional, missing keyword-only, defaulted absent,
present keyword-only, and a `*args`/`**kwargs` method (a shape this binder
declines, so it must keep its own correct behaviour).

Run:  python3 test_dict_spread_method_call.py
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
    'method_present': ('''\
struct C:
    def m(self, a):
        return a
c = C()
d = {"a": 3}
print(c.m(**d))
''', '3'),
    'method_missing_positional': ('''\
struct C:
    def m(self, a):
        return a
c = C()
d = {}
try:
    print(c.m(**d))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: m() missing 1 required positional argument: 'a'"),
    'method_missing_kwonly': ('''\
struct C:
    def m(self, *, a):
        return a
c = C()
d = {}
try:
    print(c.m(**d))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: m() missing 1 required keyword-only argument: 'a'"),
    'method_kwonly_present': ('''\
struct C:
    def m(self, *, a):
        return a
c = C()
d = {"a": 4}
print(c.m(**d))
''', '4'),
    'method_default_absent': ('''\
struct C:
    def m(self, a=5):
        return a
c = C()
d = {}
print(c.m(**d))
''', '5'),
    'method_varargs_kwargs_control': ('''\
struct C:
    def m(self, *args, **kwargs):
        return len(args) + len(kwargs)
c = C()
d = {"a": 1, "b": 2}
print(c.m(**d))
''', '2'),
}

ENGINES = {
    'fire run': lambda path: [sys.executable, FIRE, 'run', path],
    'fire --jit': lambda path: [sys.executable, FIRE, '--jit', path],
}


def run_engine(argv):
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def main():
    # TMPDIR is the worktree's git-ignored .tmp; mkdtemp honours it.
    workdir = tempfile.mkdtemp(prefix='dict_spread_method_')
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
