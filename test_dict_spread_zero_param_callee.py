#!/usr/bin/env python3
"""A `**dict` spread into a ZERO-parameter callee compiles and binds.

`def f(): ...; f(**{})` is valid Python: CPython evaluates the empty mapping
and calls the function. The spread binder used to decline it -- its opening
guard (`if not param_names and not expected_params`) cannot tell a known
zero-parameter callee from a callee whose signature this compile does not
know -- and the fallback passed the mapping as a positional argument, so the
build failed with "too many arguments to function 'f'; expected 0, have 1"
(and a non-empty mapping, CPython's unexpected-keyword TypeError, failed the
same way at compile time instead of raising at run time).

The binder now admits the shape only on positive evidence -- the one
definition `_root_function_def` finds for the callee declares no parameters
at all -- and its existing leftover-key check raises CPython's
`TypeError: f() got an unexpected keyword argument 'x'` for a non-empty
mapping. An unfound def keeps the old decline. This runs each program
through CPython, `fire.py run` and `fire.py --jit` and requires all three
to print the hardcoded CPython output, exit 0.

Run:  python3 test_dict_spread_zero_param_callee.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
TIMEOUT = 900

PROGRAMS = {
    'empty_literal': ('''\
def f():
    return 7
print(f())
print(f(**{}))
''', '7\n7'),
    'empty_var': ('''\
def f():
    return 7
d = {}
print(f(**d))
''', '7'),
    'unexpected_key': ('''\
def f():
    return 7
try:
    print(f(**{"x": 1}))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: f() got an unexpected keyword argument 'x'"),
    # A positional beside the spread is still CPython's surplus TypeError:
    # the admission must not swallow one positional into the empty binding
    # (the binder declines, and the static binding judgment raises).
    'surplus_positional': ('''\
def f():
    return 7
try:
    print(f(1, **{}))
except TypeError:
    print("TypeError")
''', 'TypeError'),
    # The plain-call twins: the static binding judgment used to bail on an
    # empty name list altogether, so a surplus positional (or an unexpected
    # keyword) on a zero-parameter callee reached GCC as a call to a
    # zero-parameter function with arguments -- a build failure instead of
    # CPython's catchable TypeError.
    'plain_surplus_and_unexpected': ('''\
def f():
    return 7
try:
    print(f(1))
except TypeError as e:
    print("TypeError:", e)
try:
    print(f(x=1))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: f() takes 0 positional arguments but 1 was given\n"
     "TypeError: f() got an unexpected keyword argument 'x'"),
    # Controls for the other empty-name-list callees the judgment now
    # reaches: a `*args`-only callee accepts any positional surplus (and an
    # empty spread binds the empty pack), while a `**kw`-only callee takes
    # no positional at all.
    'star_only_control': ('''\
def f(*xs):
    return len(xs)
print(f(1, 2))
print(f(**{}))
''', '2\n0'),
    'kwonly_dict_positional_raises': ('''\
def g(**kw):
    return len(kw)
try:
    print(g(1))
except TypeError as e:
    print("TypeError:", e)
''', "TypeError: g() takes 0 positional arguments but 1 was given"),
    # Control: a `**kw`-only callee is NOT a zero-parameter callee, and the
    # admission must not change its binding.
    'only_kwargs_control': ('''\
def g(**kw):
    return str(len(kw))
print(g(**{}))
print(g(**{"a": 1}))
''', '0\n1'),
}

ENGINES = {
    'python3': lambda path: [sys.executable, path],
    'fire run': lambda path: [sys.executable, FIRE, 'run', path],
    'fire --jit': lambda path: [sys.executable, FIRE, '--jit', path],
}


def run_engine(argv):
    proc = subprocess.run(argv, capture_output=True, text=True,
                          timeout=TIMEOUT)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def main():
    workdir = tempfile.mkdtemp(prefix='dict_spread_zero_param_')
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
