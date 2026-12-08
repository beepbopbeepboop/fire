"""Regression (contextlib part1): awaiting an async method whose signature is
`async def __aexit__(self, *exc_details)` with positional arguments.

Compile-only: the cpp coroutine backend must accept the module (no fallback
refusal) and emit a co_await for the call. Covers the arity defect in
bugs/CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part1.md.
"""
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

SRC = r'''import asyncio

class Box:
    async def __aexit__(self, *exc_details):
        return False

async def main_async() -> Int:
    b = Box()
    await b.__aexit__(1, 2, 3)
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


def test_aexit_vararg_await_compiles():
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='aexit_vararg.mojo')
    except Exception as e:
        check('await __aexit__(*exc_details) compiles on cpp backend', False,
              f'exception: {e}')
        return
    check('await __aexit__(*exc_details) compiles on cpp backend',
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
