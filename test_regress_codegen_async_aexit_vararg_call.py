"""Regression (contextlib part1): awaiting an async method whose signature is
`async def __aexit__(self, *exc_details)` with positional arguments.

Compile-only: the cpp coroutine backend must accept the module (no fallback
refusal) and emit a co_await for the call, with the `*args` tail packed into
the callee's MojoList slot. Covers the contextlib async-with part1 defect
(await of a compiled async method on an instance was refused outright).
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


def _compile_cpp(src, label):
    try:
        _c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            src, filename=f'{label}.mojo')
    except Exception as e:
        check(f'{label}: compiles on cpp backend', False, f'exception: {e}')
        return None
    return cpp_code or ''


def test_aexit_vararg_await_compiles():
    cpp_code = _compile_cpp(SRC, 'aexit_vararg')
    if cpp_code is None:
        return
    check('await __aexit__(*exc_details) compiles on cpp backend',
          'co_await' in cpp_code, f'cpp_len={len(cpp_code)}')


def test_aexit_vararg_await_packs_star_args():
    # The callee's `*exc_details` slot is ONE `MojoList *`: the three
    # positional arguments must be packed into it, and the receiver passed as
    # the leading int64_t `self` word. Raw `(1, 2, 3)` against a `MojoList *`
    # parameter is invalid C++ and was the emitted shape before this fix.
    cpp_code = _compile_cpp(SRC, 'aexit_pack')
    if cpp_code is None:
        return
    await_line = next((ln for ln in cpp_code.splitlines()
                       if 'co_await' in ln and '__aexit__' in ln), '')
    check('await __aexit__(1, 2, 3) packs the three args into a MojoList',
          'mojo_list_append_int' in await_line and 'mojo_list_new' in await_line,
          f'line={await_line.strip()[:160]!r}')
    check('await __aexit__ passes the receiver as the leading self word',
          '_impl ((int64_t)(intptr_t)(b),' in await_line,
          f'line={await_line.strip()[:160]!r}')


FIXED_ARITY_SRC = r'''class Box:
    async def m(self, x: Int) -> Int:
        return x

async def main_async() -> Int:
    b = Box()
    y = await b.m(1)
    return y
'''


def test_method_fixed_arity_await_compiles():
    cpp_code = _compile_cpp(FIXED_ARITY_SRC, 'method_fixed')
    if cpp_code is None:
        return
    check('await b.m(1) on a compiled async method compiles on cpp backend',
          'co_await' in cpp_code, f'cpp_len={len(cpp_code)}')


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
