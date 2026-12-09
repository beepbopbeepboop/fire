"""Regression (contextlib part2): awaiting a PARAMETER as a callee with
star-args, `await cb(*args, **kwds)` inside an `async def`.

Compile-only: the cpp coroutine backend must accept the module (no fallback
refusal) and emit a co_await. Covers the parameter-callee await defect —
awaiting a callable-valued PARAMETER (an arbitrary awaitable-producing
callable, not a compiled async function this module knows by name) with a
`*`/`**` spread, lowered through the runtime dynamic-call path and the
generic dynamic awaiter. (The tracking doc was deleted once this test went
green; the defect is the `await <word-typed parameter>(...)` refusal.)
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
    async def __aexit__(self, *exc_info):
        pass

async def inner(cb, *args, **kwds):
    await cb(*args, **kwds)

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


def test_param_callee_star_args_compiles():
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='param_callee.mojo')
    except Exception as e:
        check('await param-callee(*args, **kwds) compiles on cpp backend', False,
              f'exception: {e}')
        return
    check('await param-callee(*args, **kwds) compiles on cpp backend',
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
