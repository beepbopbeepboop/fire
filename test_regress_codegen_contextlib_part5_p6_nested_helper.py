"""Regression (contextlib exit-wrapper part5-part6): a nested sync `def`
called from a compiled COROUTINE body, without and with a read of an
enclosing local.

Lib/contextlib.py's AsyncExitStack.__aexit__ defines

    def _fix_exception_context(new_exc, old_exc):
        ...
        if exc_context is frame_exc:
            break

and calls it from the coroutine. The GENERATOR unit already compiles such
helpers (`_cpp_compile_nested_sync_helpers` in cpp_async.py), but the async
unit never runs that pass, so the call refuses with

    a call to unresolved callee '_fix_exception_context(...)' is not
    supported in a compiled generator/coroutine body

Both reduced shapes below are refused today; a non-capturing helper of the
same shape compiles when the enclosing function is a generator.

Compile-only: each coroutine must compile and emit a co_await.

Run:  python3 test_regress_codegen_contextlib_part5_p6_nested_helper.py
"""
import os
import re
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

PLAIN_SRC = r'''async def tick():
    pass

async def with_helper():
    def plus_one(x):
        return x + 1
    await tick()
    n = 5
    return plus_one(n)

def main():
    pass
'''

CAPTURE_SRC = r'''async def tick():
    pass

async def with_capture():
    k = 7
    def plus_k(x):
        return x + k
    await tick()
    n = 5
    return plus_k(n)

def main():
    pass
'''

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


def _compiles(name, src, filename):
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            src, filename=filename)
    except Exception as e:
        check(name, False, f'exception: {e}')
        return
    check(name,
          bool(cpp_code) and 'co_await' in cpp_code and
          'unresolved callee' not in cpp_code,
          f'cpp_len={len(cpp_code or "")}')


def test_nested_helper_in_a_coroutine_compiles():
    _compiles('nested sync helper in a coroutine compiles', PLAIN_SRC,
              'nested_helper.mojo')


def test_nested_capturing_helper_in_a_coroutine_compiles():
    _compiles('nested capturing helper in a coroutine compiles', CAPTURE_SRC,
              'nested_helper_capture.mojo')


def test_nested_capturing_helper_threads_the_capture_through_the_call():
    # The enclosing local `k` must ride along as a trailing parameter: the
    # helper's signature takes it and the call site passes `k` after `n`.
    # Without the threading the call is `plus_k(n)` against a one-parameter
    # helper and the body reads an unbound `k`, which the compile-only check
    # above cannot see.
    _, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
        CAPTURE_SRC, filename='nested_helper_capture.mojo')
    sig = re.search(r'static int64_t \w+_h_plus_k \(int64_t x, int64_t k\) \{',
                    cpp_code or '')
    call = re.search(r'\w+_h_plus_k\(n, k\)', cpp_code or '')
    check('capturing helper takes k as a trailing parameter and the call passes it',
          bool(sig) and bool(call),
          f'sig={bool(sig)} call={bool(call)}')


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
