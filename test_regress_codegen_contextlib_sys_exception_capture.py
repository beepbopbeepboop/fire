"""Regression (contextlib exit-wrapper part5-part7): `sys.exception()` in a
compiled coroutine body, as in AsyncExitStack.__aexit__ (Lib/contextlib.py:
`frame_exc = sys.exception()`, then a nested sync helper captures `frame_exc`).

Before the fix the call emitted `(int64_t)0.exception()` (invalid C++: `sys`
is the module-member stub `0`, and the generic member-call fallback appended
`.exception()` to it), and the untyped target made a nested helper capturing
it unregisterable.

Cases:
  (a) `frame_exc = sys.exception()` alone: the emitted C++ contains neither
      `0.exception()` nor a refusal.
  (b) the captured-helper shape: the helper capturing `frame_exc` compiles,
      and the module emits a co_await.

Run:  python3 test_regress_codegen_contextlib_sys_exception_capture.py
"""
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

CASE_A = r'''async def tick():
    pass

async def f(x):
    await tick()
    frame_exc = sys.exception()
    return 0

def main():
    pass
'''

CASE_B = r'''async def tick():
    pass

async def f(x):
    await tick()
    frame_exc = sys.exception()
    def helper(a, b):
        if a is frame_exc:
            return
        a.__context__ = b
    try:
        x = 1
    except BaseException as e:
        helper(e, x)
    return 0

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


def _compile_cpp(src, name):
    try:
        _c, cpp = gimple_codegen.compile_to_gimple_with_cpp(src, filename=name)
        return cpp or '', None
    except Exception as e:  # refusal or crash: both are failures here
        return '', f'{type(e).__name__}: {e}'


def test_sys_exception_call_lowers_to_a_real_word():
    cpp, err = _compile_cpp(CASE_A, 'sys_exception_a.mojo')
    check('(a) sys.exception() in a coroutine compiles',
          err is None and bool(cpp) and 'co_await' in cpp,
          err or f'cpp_len={len(cpp)}')
    check('(a) no invalid `0.exception()` member call in the C++',
          '.exception()' not in cpp,
          'found an unlowered sys.exception() call in emitted C++')


def test_helper_capturing_sys_exception_compiles():
    cpp, err = _compile_cpp(CASE_B, 'sys_exception_b.mojo')
    check('(b) helper capturing sys.exception() compiles',
          err is None and 'co_await' in cpp and 'unresolved callee' not in cpp,
          err or 'refused or no co_await')
    check('(b) no invalid `0.exception()` member call in the C++',
          '.exception()' not in cpp, 'found an unlowered sys.exception() call')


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
    ok = run_all()
    if ok:
        print('PASS  sys.exception() and a helper capturing it compile')
    sys.exit(0 if ok else 1)
