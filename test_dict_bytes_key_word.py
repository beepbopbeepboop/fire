#!/usr/bin/env python3
"""Regression: a BYTES dict key stored through an untyped variable lands in
the keykind-1 bytes domain, readable by a bytes-literal read.

`d[k] = v` with an untyped `k` forced a word slot (mixed-kind call sites).
For a bytes word `_kw_kind` used to return the repr TEXT (`b'bk'`) and store
in the str domain, while a bytes-literal read probes keykind 1 — so the
store and the read disagreed and `d[b'bk']` raised KeyError even though the
same bytes value had just been stored. The isolated typed shape (every call
site passes bytes, so the param is typed `MojoBytes *`) already worked
because it lowers to the typed `mojo_dict_set_bytes_*` path.

The fix makes `_kw_kind` return _KW_BYTES for bare/boxed bytes so every
`_kw` twin stores/reads through the keykind-1 bytes domain, same as the
typed path.

Every case is a whole PROGRAM run twice — compiled through the GIMPLE
backend, and by CPython on the same text — and stdout AND exit status must
agree.

Run:  python3 test_dict_bytes_key_word.py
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
    # 1. The bug: bytes key stored through an untyped parameter (word slot
    #    forced by a mixed-kind call site) must be readable by a bytes
    #    literal and by `in`.
    db = {}
    store_word(db, None, 'nx')
    store_word(db, b'bk', 'bv')
    print(db[b'bk'])
    print(b'bk' in db)
    print(len(db))
    # 2. Overwrite through the same word path.
    store_word(db, b'bk', 'bv2')
    print(db[b'bk'])
    print(len(db))
    # 3. Isolated typed shape (every call site passes bytes) must keep
    #    working: the param types as MojoBytes* and lowers to the typed
    #    bytes-key path.
    dt = {}
    dt[b'x'] = 'one'
    dt[b'y'] = 'two'
    print(dt[b'x'])
    print(dt[b'y'])
    print(b'x' in dt)
    print(b'z' in dt)
    # 4. A bytes key stored through the word path must not collide with a
    #    str key of the same text.
    dm = {}
    store_word(dm, None, 'nx')
    store_word(dm, b'k', 'bytes')
    store_word(dm, 'k', 'str')
    print(dm[b'k'])
    print(dm['k'])
    print(len(dm))

main()
'''

EXPECTED = b'bv\nTrue\n2\nbv2\n2\none\ntwo\nTrue\nFalse\nbytes\nstr\n3\n'


def compile_and_run(src, name, tmp):
    ir = compile_to_gimple(src)
    c_path = os.path.join(tmp, name + '.c')
    exe = os.path.join(tmp, name)
    with open(c_path, 'w') as f:
        f.write(ir)
    gcc = find_gcc()
    cmd = [gcc, '-O1', '-I', RUNTIME, c_path,
           os.path.join(RUNTIME, 'fire_runtime.c'),
           '-lm', '-lpthread', '-o', exe]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        return None, ('COMPILE FAIL\n' + r.stdout + r.stderr)
    r = subprocess.run([exe], capture_output=True, timeout=30)
    return r.returncode, r.stdout


def main():
    with tempfile.TemporaryDirectory(prefix='dict_bytes_kw_') as tmp:
        rc, out = compile_and_run(PROGRAM, 'prog', tmp)
        if rc is None:
            print('FAIL: compiled program did not compile')
            print(out)
            return 1
        if rc != 0:
            print('FAIL: compiled program exited %d' % rc)
            print(out.decode('utf-8', errors='replace'))
            return 1
        if out != EXPECTED:
            print('FAIL: compiled output mismatch')
            print('expected:')
            print(EXPECTED.decode('utf-8'))
            print('got:')
            print(out.decode('utf-8', errors='replace'))
            return 1

    # CPython reference.
    with tempfile.NamedTemporaryFile('w', suffix='.py', delete=False) as f:
        f.write(PROGRAM)
        py_path = f.name
    try:
        r = subprocess.run([sys.executable, py_path], capture_output=True, timeout=30)
    finally:
        os.unlink(py_path)
    if r.returncode != 0 or r.stdout != EXPECTED:
        print('FAIL: CPython reference disagrees (test is wrong)')
        print('rc=', r.returncode)
        print(r.stdout.decode('utf-8', errors='replace'))
        return 1

    print('ok')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
