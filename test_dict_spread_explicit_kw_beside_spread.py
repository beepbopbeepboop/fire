#!/usr/bin/env python3
"""An explicit keyword beside a `**` spread into a `**kwargs` slot compiles.

The defect (one split part of the GIR self-host worklist's `**dict`
spread binder): in `_try_lower_call_with_dict_spreads`
(`mojo/backend_gimple/emit_calls.py`)
the merged-kwargs loop called `gen._rt_void('mojo_dict_set_*', [...])`
with typed `(ctype, value)` PAIRS, but `_rt_void` takes VALUES (see
`_rt_args` in `emit_resolve.py`). The IR builder then choked on a tuple
and every `--jit` build of a callee with an explicit keyword beside a
`**` spread into its `**kwargs` slot died, while `fire.py run` (the
interpreter) already printed CPython's output.

Each program below is written as both `.py` and `.mojo` and run through
CPython, `fire.py run` and `fire.py --jit`; all three stdout+rc must
agree on the one expected line. The first three are the bug doc's Goal
shapes verbatim (int arm, plus the two `g()` shapes); the fourth pins
the loop's double arm via an explicit float extra (the doc's two `g()`
shapes both carry an explicit *string* extra, so they exercise the str
arm); the last three are the controls that were already green: extra
key in the spread only, no extra key, and a fixed-parameter callee.

Run:  python3 test_dict_spread_explicit_kw_beside_spread.py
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
# extensions so `fire.py run`/`--jit` see `.mojo` and `python3` sees `.py`.
PROGRAMS = {
    'explicit_int_beside_spread': ('''\
def f(a, **kw):
    return a + len(kw) * 10
print(f(1, b=2, **{"c": 3}))
''', '21'),
    'explicit_str_beside_double_spread': ('''\
def g(a, **kw):
    return len(kw)
print(g(0, s="x", **{"d": 1.5}))
''', '2'),
    'explicit_str_beside_str_spread': ('''\
def g(a, **kw):
    return len(kw)
print(g(0, s="x", **{"t": "y"}))
''', '2'),
    'explicit_double_beside_spread': ('''\
def g(a, **kw):
    return len(kw)
print(g(0, s=1.5, **{"t": "y"}))
''', '2'),
    'control_spread_only': ('''\
def f(a, **kw):
    return a + len(kw) * 10
print(f(**{"a": 1, "c": 30}))
''', '11'),
    'control_no_extra': ('''\
def f(a, **kw):
    return a + len(kw) * 10
print(f(**{"a": 1}))
''', '1'),
    'control_fixed_param': ('''\
def h(a, b, **kw):
    return a + b + len(kw) * 10
print(h(1, **{"b": 2, "c": 3}))
''', '13'),
}


def run_engine(argv):
    proc = subprocess.run(argv, capture_output=True, text=True,
                          timeout=TIMEOUT)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def main():
    # TMPDIR is the worktree's git-ignored .tmp; mkdtemp honours it.
    workdir = tempfile.mkdtemp(prefix='dict_spread_explicit_kw_')
    failures = []
    try:
        for name, (source, expected) in PROGRAMS.items():
            py_path = os.path.join(workdir, name + '.py')
            mojo_path = os.path.join(workdir, name + '.mojo')
            for path in (py_path, mojo_path):
                with open(path, 'w') as fh:
                    fh.write(source)
            engines = {
                'python3': [sys.executable, py_path],
                'fire run': [sys.executable, FIRE, 'run', mojo_path],
                'fire --jit': [sys.executable, FIRE, '--jit', mojo_path],
            }
            for engine, argv in engines.items():
                rc, out, err = run_engine(argv)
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
    total = len(PROGRAMS) * 3
    print(f'{total - len(failures)}/{total} engine outputs agree')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
