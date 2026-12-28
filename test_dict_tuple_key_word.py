#!/usr/bin/env python3
"""Regression: a TUPLE dict key held in an untyped variable is keyed by its
CONTENT, and reads back as the tuple.

`d[k] = v` with an untyped `k` (a parameter, a mixed-kind word) used to key
the entry by the tuple's repr TEXT — `mojo_dict_key_word` rendered the
container by its display spelling — while the same tuple in a dict literal or
a `_kw` store keyed by `mojo_dict_key_for`'s CONTENT key. One logical key,
two spellings: the literal-tuple read missed the word-stored entry (KeyError
against itself), and iteration yielded the text, not the tuple — the
self-built compiler's `for (kind, base, args), m in work.alias.items()`
segfaulted on it (the workaround in elab_intu re-spelled the key as a tuple
literal; bugs/CODEGEN_selfhost_workarounds_hide_compiler_gaps item 3).

The fix routes the word key to the run-time `_kw` twins (`_kw_kind` now
covers the box kinds the text spelling used to answer, kind for kind), so
ONE dispatch decides the domain for every key path.

Every case is a whole PROGRAM run twice — compiled through the GIMPLE
backend, and by CPython on the same text — and stdout AND exit status must
agree. Before the fix the iteration printed the key as `<class 'str'>` and
the cross-path read raised KeyError, so every assertion below FAILED here.

Run:  python3 test_dict_tuple_key_word.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc  # noqa: E402
from gimple_codegen import compile_to_gimple  # noqa: E402

RUNTIME = os.path.join(HERE, 'runtime')

PROGRAM = r'''
def store_word(d, k, v):
    d[k] = v

def main():
    # 1. The bug: a tuple stored through an untyped PARAMETER. The read back
    #    through a literal tuple must HIT (one content-keyed domain), and
    #    iteration must yield the TUPLE, not its text.
    d = {}
    store_word(d, ('a', 1), 'v')
    print(d[('a', 1)])
    print(('a', 1) in d)
    for k in d:
        print(k, type(k))
    d[('b', 2)] = 'w'
    print(len(d))
    print(d.get(('b', 2), 'miss'))
    # 2. The same tuple from two call sites is one key.
    d2 = {}
    store_word(d2, ('x', 2), 1)
    store_word(d2, ('x', 2), 2)
    print(len(d2), d2[('x', 2)])
    # 3. A nested tuple key.
    dn = {}
    store_word(dn, (('x', 1), 2), 'deep')
    print(dn[(('x', 1), 2)])
    # 4. The other key kinds through the same word path keep their domains:
    #    a mixed-kind str (a str box), None, an int, and the str "5" beside
    #    the int 5 (CPython: two entries, one integer slot for True/1).
    m = {}
    s = 3000000000
    s = 'sk'
    store_word(m, s, 6)
    print(m['sk'])
    store_word(m, None, 'n')
    print(m[None])
    store_word(m, 5, 'five')
    print(m[5])
    store_word(m, '5', 'strfive')
    print(len(m))
    for k in m:
        print(repr(k))
    # 5. A None box read out of a mixed list, used as a key: the None domain
    #    is the same entry the literal `None` key wrote.
    mixed = [None, 'x']
    dnone = {}
    dnone[None] = 0
    for e in mixed:
        dnone[e] = 1
    print(dnone[None], dnone['x'], len(dnone))
    # 6. A str box from a mixed read keys as its text.
    mm = ['abc', 5]
    ds = {}
    for e in mm:
        if e == 'abc':
            ds[e] = 2
    print(ds['abc'])

main()
'''

_PASS = 0
_FAIL = 0


def _run_compiled(src, tag):
    c = compile_to_gimple(src, filename=tag + '.py')
    tmp = tempfile.mkdtemp(prefix='dtup_kw_')
    cfile = os.path.join(tmp, 't.c')
    exe = os.path.join(tmp, 't')
    with open(cfile, 'w') as f:
        f.write(c)
    r = subprocess.run([find_gcc(), '-fgimple', '-I' + RUNTIME, '-o', exe,
                        cfile, os.path.join(RUNTIME, 'fire_runtime.c')],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None, 'gcc failed: ' + r.stderr[-400:]
    p = subprocess.run([exe], capture_output=True, text=True)
    return (p.returncode, p.stdout), ''


def main():
    global _PASS, _FAIL
    py = subprocess.run([sys.executable, '-c', PROGRAM], capture_output=True,
                        text=True)
    if py.returncode != 0:
        print('FAIL  the CPython reference itself failed: ' + py.stderr[-300:])
        return 1
    got, why = _run_compiled(PROGRAM, 'dict_tuple_key_word')
    if why:
        print('FAIL  build: ' + why)
        _FAIL += 1
    elif got != (py.returncode, py.stdout):
        print('FAIL  compiled %r != CPython %r' % (got, (py.returncode, py.stdout)))
        _FAIL += 1
    else:
        print('PASS  tuple dict keys through untyped variables are content-keyed '
              'and read back as tuples (6 domains)')
        _PASS += 1
    print('Results: %d passed, %d failed' % (_PASS, _FAIL))
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())