#!/usr/bin/env python3
"""A `**dict` spread honours a parameter's TAGGED default (bool / None).

A parameter whose declared default is `True`/`False`/`None` (or that a call
site passes a bool/None literal for) is declared the TAGGED word: the ordinary
call path boxes the omitted default by its own kind (`mojo_box_from_bool`,
`mojo_box_none`) before it reaches the callee, and the callee's `str()` renders
it `True`/`False`/`None`. A `**dict` spread binds the same parameter by name
at run time, and it used to skip both halves of that rule:

  * the default fallback handed the raw `1`/`0` to `mojo_dict_pop_int`, so
    `def f(a, flag=True); f(**{"a": 5})` printed `5|1` where CPython prints
    `5|True`;
  * a value the mapping DID carry lost its kind on the way out, because
    `mojo_dict_pop_int` answers the slot's bare value: `f(**{"a": 5,
    "flag": False})` printed `5|0`, and `f(**{"a": 5, "val": None})` printed
    `5|0`.

The binder now boxes the default by its own kind and reads a tagged slot with
`mojo_dict_pop_tagged`, which answers every non-int kind boxed by its own and
the boxed default on a miss. This runs each program through CPython,
`fire.py run` and `fire.py --jit` and requires all three to print the
hardcoded CPython output, exit 0.

Run:  python3 test_dict_spread_tagged_default.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
TIMEOUT = 900

# Valid Mojo AND valid Python: one text per program, written under both
# extensions so `fire.py run` and `python3` each see a file they accept.
PROGRAMS = {
    'bool_default_absent': ('''\
def f(a, flag=True):
    return str(a) + "|" + str(flag)
print(f(**{"a": 5}))
print(f(5))
''', '5|True\n5|True'),
    'bool_default_supplied': ('''\
def f(a, flag=True):
    return str(a) + "|" + str(flag)
print(f(**{"a": 5, "flag": False}))
print(f(**{"a": 5, "flag": True}))
''', '5|False\n5|True'),
    'none_default_absent': ('''\
def f(a, val=None):
    return str(a) + "|" + str(val)
print(f(**{"a": 5}))
print(f(5))
''', '5|None\n5|None'),
    'none_default_supplied': ('''\
def f(a, val=None):
    return str(a) + "|" + str(val)
print(f(**{"a": 5, "val": 9}))
print(f(**{"a": 5, "val": None}))
''', '5|9\n5|None'),
    # A plain int default keeps its bare word (not a box): the tagged rule is
    # for the kinds whose bare words are indistinguishable, not for ints.
    'int_default_control': ('''\
def f(a, n=0):
    return str(a) + "|" + str(n)
print(f(**{"a": 5}))
print(f(**{"a": 5, "n": 7}))
''', '5|0\n5|7'),
    # A call site's bool literal is the third source of the tagged slot, so an
    # omitted default beside it is boxed too.
    'callsite_tagged_control': ('''\
def f(a, n=0):
    return str(a) + "|" + str(n)
print(f(**{"a": 5}))
print(f(5, True))
''', '5|0\n5|True'),
    'mixed_tagged_defaults': ('''\
def f(a, flag=True, val=None, n=3):
    return str(a) + "|" + str(flag) + "|" + str(val) + "|" + str(n)
print(f(**{"a": 5}))
print(f(**{"a": 5, "flag": False, "val": 2, "n": 4}))
''', '5|True|None|3\n5|False|2|4'),
    # The method path hands the binder the method's own slots; its tagged rows
    # are keyed like the method's names, and the same two halves apply.
    'method_tagged_default': ('''\
class C:
    def m(self, a, flag=True):
        return str(a) + "|" + str(flag)
print(C().m(**{"a": 5}))
print(C().m(**{"a": 5, "flag": False}))
''', '5|True\n5|False'),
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
    # TMPDIR is the worktree's git-ignored .tmp; mkdtemp honours it.
    workdir = tempfile.mkdtemp(prefix='dict_spread_tagged_')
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
