"""Regression: a contextlib-shaped `_AsyncGeneratorContextManager.__aexit__`
body compiles and runs end to end through the compiled `async with` protocol.

Covers the contextlib `__aexit__` shape of CODEGEN_contextlib_aexit_dynamic_await_on_async_generator
(part 6: held exception value fed to `athrow`, the `_cpp_athrow_exc_parts` fallback).
The class is the __aexit__ body verbatim: `await anext(self.gen)` on the
no-exception path, `await self.gen.athrow(value)` on the exception path, and
`await self.gen.aclose()` inside `finally:`. The generator lives in the field
`self.gen` and its type is not statically known to the method.

Two programs, each compiled AND run; both compiles must succeed.
  1. agen_ok stops on the second anext -> prints `1\\n0\\n`.
  2. agen_nostop does not stop -> the else/raise path runs, the finally's
     aclose prints `closed`, and the RuntimeError reaches the caller:
     prints `1\\nclosed\\ncaught\\n0\\n`.
"""
import os

os.environ.setdefault('MOJO_CORO', 'cpp')

import subprocess

from test_regress_codegen_async_with_aenter_boxed import _build_async_program
from exec_budget import RUN_TIMEOUT_S

_PASS = 0
_FAIL = 0


def check(name, cond, detail=''):
    global _PASS, _FAIL
    if cond:
        _PASS += 1
        print(f'PASS: {name}')
    else:
        _FAIL += 1
        print(f'FAIL: {name}' + (f' -- {detail}' if detail else ''))


CLASS_AND_STOP = '''
class AGCM:
    def __init__(self):
        self.gen = {gen}()
    async def __aenter__(self) -> Int:
        return await anext(self.gen)
    async def __aexit__(self, typ, value, traceback) -> Bool:
        if typ is None:
            try:
                await anext(self.gen)
            except StopAsyncIteration:
                return False
            else:
                try:
                    raise RuntimeError("generator didn't stop")
                finally:
                    await self.gen.aclose()
        else:
            try:
                await self.gen.athrow(value)
            except StopAsyncIteration:
                return False
            finally:
                await self.gen.aclose()
        return True
'''

PROGRAM_OK = '''import asyncio

async def agen_ok():
    yield 1
''' + CLASS_AND_STOP.format(gen='agen_ok') + '''
async def drive() -> Int:
    async with AGCM() as v:
        print(v)
    return 0

def main():
    print(asyncio.run(drive()))
'''

PROGRAM_NOSTOP = '''import asyncio

async def agen_nostop():
    try:
        yield 1
        yield 2
    except GeneratorExit:
        print("closed")
        raise
''' + CLASS_AND_STOP.format(gen='agen_nostop') + '''
async def drive() -> Int:
    try:
        async with AGCM() as v:
            print(v)
    except RuntimeError:
        print("caught")
    return 0

def main():
    print(asyncio.run(drive()))
'''


def _run(name, src, expected_stdout):
    try:
        exe = _build_async_program(src)
    except Exception as e:
        check(f'{name}: compiles', False, f'exception: {e}')
        return
    check(f'{name}: compiles', True)
    r = subprocess.run([exe], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
    check(f'{name}: runs with rc 0', r.returncode == 0,
          f'rc={r.returncode} stderr={r.stderr}')
    check(f'{name}: exact stdout', r.stdout == expected_stdout, repr(r.stdout))


def test_stop_path_returns_false():
    _run('agen_ok', PROGRAM_OK, '1\n0\n')


def test_nostop_path_runs_else_raise_and_finally_aclose():
    _run('agen_nostop', PROGRAM_NOSTOP, '1\nclosed\ncaught\n0\n')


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
    import sys
    sys.exit(0 if run_all() else 1)
