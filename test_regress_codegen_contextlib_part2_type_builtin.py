"""Regression (contextlib exit-wrapper part2): the builtin `type(x)` call in a
compiled coroutine body, as in AsyncExitStack.enter_async_context
(Lib/contextlib.py: `cls = type(cm)`, then `await _enter(cm)`).

Compile-only: the cpp coroutine backend must accept a coroutine that calls
`type(x)` and awaits (no "cannot compile module" refusal) and emit a co_await.
Before the fix the refusal named `type(...)` as an unresolved callee.

Run:  python3 test_regress_codegen_contextlib_part2_type_builtin.py
"""
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

SRC = r'''async def tick():
    pass

async def enter_one(x):
    cls = type(x)
    await tick()
    return 1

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


def test_type_builtin_in_coroutine_compiles():
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='type_builtin.mojo')
    except Exception as e:
        check('type(x) builtin in a coroutine body compiles', False,
              f'exception: {e}')
        return
    check('type(x) builtin in a coroutine body compiles',
          bool(cpp_code) and 'co_await' in cpp_code and
          'unresolved callee' not in cpp_code,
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
