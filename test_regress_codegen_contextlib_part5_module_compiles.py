"""Regression (contextlib exit-wrapper part5): the WHOLE of CPython's
Lib/contextlib.py compiles through the cpp coroutine backend with no
"cannot compile module" refusal, i.e. the module is not dropped to the
interpreter fallback. This is the parent bug's residue once the per-shape parts
(part2 type() builtin, part3 attribute assignment target, part4 __aenter__
returning a field) have landed.

The source is CPython's Lib, not part of this repo. Its path is taken from
$CONTEXTLIB_SRC, defaulting to the path docs/contextlib-plan.md uses. A missing
file FAILS the test; it is not skipped.

Compile-only and single-module (do_imports=False), so it is cheap (~0.3 s). The
full `fire.py build` of the module is a heavier run for the integrator and is
NOT this test.

Run:  python3 test_regress_codegen_contextlib_part5_module_compiles.py
"""
import os
import re
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

SRC_PATH = os.environ.get(
    'CONTEXTLIB_SRC', '/Users/mrs/net/Python-3.14.6/Lib/contextlib.py')

_PASS = 0
_FAIL = 0


def check(name, cond, detail=''):
    global _PASS, _FAIL
    if cond:
        print(f'PASS  {name}')
        _PASS += 1
    else:
        print(f'FAIL  {name}  {detail}')
        _FAIL += 1


def test_whole_contextlib_module_compiles():
    if not os.path.exists(SRC_PATH):
        check('Lib/contextlib.py compiles as one module', False,
              f'source not found: {SRC_PATH} (set CONTEXTLIB_SRC)')
        return
    with open(SRC_PATH) as f:
        src = f.read()
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            src, do_imports=False, filename='contextlib.py')
    except Exception as e:
        msg = re.sub(r'\s+', ' ', str(e))
        check('Lib/contextlib.py compiles as one module', False,
              msg[:400])
        return
    check('Lib/contextlib.py compiles as one module',
          bool(cpp_code) and 'co_await' in cpp_code,
          f'cpp_len={len(cpp_code or "")}')


def run_all():
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
            except Exception as e:
                check(name, False, f'exception: {e}')
    print(f'\nResults: {_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
