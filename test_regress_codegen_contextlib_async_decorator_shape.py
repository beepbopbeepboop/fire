"""Regression (contextlib part3): the AsyncContextDecorator.__call__ shape from
Lib/contextlib.py — an `async def inner(*args, **kwds)` whose body is
`async with self._recreate_cm(): return await func(*args, **kwds)`.

Compile-only: the cpp coroutine backend must accept the module (no fallback
refusal) and emit a co_await. Covers the integration shape: an `async with`
over a method-produced context manager inside a decorator's nested `async
def`, returning `await` of a CAPTURED callable parameter with a star-args
spread. (The tracking doc was deleted once this test went green; the
defects were the `return self` __aenter__ refusal and the param-callee
await refusal.) Depends on part1 (vararg __aexit__ await) and part2
(param-callee star-args).
"""
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

SRC = r'''import asyncio

class Ctx:
    async def __aenter__(self):
        return self
    async def __aexit__(self, exc_type, exc, tb):
        return False

class Dec:
    def _recreate_cm(self):
        return Ctx()

    def __call__(self, func):
        async def inner(*args, **kwds):
            async with self._recreate_cm():
                return await func(*args, **kwds)
        return inner

async def main_async() -> Int:
    return 0

def main():
    asyncio.run(main_async())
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


def test_decorator_inner_async_with_compiles():
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='decorator_shape.mojo')
    except Exception as e:
        check('AsyncContextDecorator inner (async with + await func) compiles', False,
              f'exception: {e}')
        return
    check('AsyncContextDecorator inner (async with + await func) compiles',
          bool(cpp_code) and 'co_await' in cpp_code and
          'requires compiled async' not in cpp_code,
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
