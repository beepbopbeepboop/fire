#!/usr/bin/env python3
"""A too-short/too-long tuple unpack raises ValueError, not IndexError.

`description, argspecs, _ = commands[cmdname]` where the subscript's static
type is an opaque WORD (a dict value, a boxed member, a call result typed
`int64_t`) used to read slots past the end: a one-element list raised
`IndexError: list index out of range`, and a too-long list silently dropped
the excess. CPython raises `ValueError: not enough values to unpack (expected
3, got 1)` / `ValueError: too many values to unpack (expected 2)` from the
unpack itself.

The guard is emitted by `_unpack_len_guard` (emit_stmts): when the iterable's
static type is a word, it asks the runtime LIST registry for the length first
(a word that is not a list keeps the old behaviour — a generator/opaque handle
has no slot layout to guard). The test distinguishes the exception TYPE with
two handlers (`ValueError` vs `IndexError`) and compares the message wording
with CPython's, tolerating the runtime's `<Type>: ` prefix and CPython's
", got N" suffix on the too-many form.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import platform

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc
from gimple_codegen import compile_to_gimple
from test_dict_tuple_key import RUNTIME

SRC = '''d = {'k': [1], 'm': {'a': 1}, 's': {7}}
try:
    a, b, c = d['k']
except ValueError as e:
    print('short', str(e))
except IndexError as e:
    print('short-index', str(e))
try:
    x, y = d['k'] + [2, 3]
except ValueError as e:
    print('long', str(e))
except IndexError as e:
    print('long-index', str(e))
try:
    m, n = d['k']
except ValueError as e:
    print('still-short', str(e))
except IndexError as e:
    print('still-short-index', str(e))
try:
    ok, = d['k']
    print('exact', ok)
except ValueError as e:
    print('exact-error', str(e))
# A word whose runtime kind is a DICT or a SET is the same unpack shape.
try:
    da, db = d['m']
except ValueError as e:
    print('dict-short', str(e))
except IndexError as e:
    print('dict-short-index', str(e))
try:
    sa, sb = d['s']
except ValueError as e:
    print('set-short', str(e))
except IndexError as e:
    print('set-short-index', str(e))
'''


def _run_compiled(src):
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        cfile, exe = os.path.join(tmp, 't.c'), os.path.join(tmp, 't')
        with open(cfile, 'w') as f:
            f.write(compile_to_gimple(src))
        sources = [cfile, os.path.join(RUNTIME, 'fire_runtime.c')]
        arch = ('fire_coro_ctx_aarch64.S'
                if platform.machine().lower() in ('arm64', 'aarch64')
                else 'fire_coro_ctx_generic.c')
        sources += [os.path.join(RUNTIME, x) for x in
                    ('fire_coro_gen.c', 'fire_coro.c', 'fire_async_sched.c', arch)]
        r = subprocess.run([find_gcc(), '-fgimple', '-I' + RUNTIME, '-o', exe, *sources, '-lm'],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-800:]
        return subprocess.run([exe], capture_output=True, text=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _normalize(line):
    """`label message` -> (label, message) with the runtime's `<Type>: `
    prefix removed, so the wording can be compared with CPython's."""
    label, _, msg = line.partition(' ')
    for pref in ('ValueError: ', 'IndexError: '):
        if msg.startswith(pref):
            msg = msg[len(pref):]
    return label, msg


def main():
    p = _run_compiled(SRC)
    want = subprocess.run([sys.executable, '-c', SRC], capture_output=True,
                          text=True).stdout.splitlines()
    problems = []
    if p.returncode != 0:
        problems.append(f'exit {p.returncode}: {p.stderr[-300:]}')
    got = p.stdout.splitlines()
    if len(got) != len(want):
        problems.append(f'{len(got)} output lines, CPython {len(want)}: {got!r}')
    else:
        for g, w in zip(got, want):
            gl, gm = _normalize(g)
            wl, wm = _normalize(w)
            if gl != wl:
                problems.append(f'line label {gl!r}, CPython {wl!r} ({g!r})')
            elif 'index' in gl:
                problems.append(f'the unpack raised IndexError where CPython '
                                f'raises ValueError: {g!r}')
            else:
                # The runtime message carries the same "not enough/too many
                # values to unpack" wording; the too-many form omits
                # CPython's ", got N".
                core = wm.split(', got ')[0]
                if not gm.startswith(core):
                    problems.append(f'message {gm!r} does not start with '
                                    f'CPython {core!r}')
    if problems:
        for _problem in problems:
            print(f'FAIL  {_problem}')
        return 1
    print('PASS  unpack_length_error: a length mismatch raises ValueError '
          '(not IndexError) with CPython\'s wording')
    return 0


if __name__ == '__main__':
    sys.exit(main())
