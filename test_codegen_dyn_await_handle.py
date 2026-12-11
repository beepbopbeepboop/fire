"""Regression: dynamic `await` of a stored compiled-async coroutine handle.

Part 1 of the contextlib `__aexit__` dynamic-await work (the type-erased
dynamic await): `await c` where `c = inner()` earlier (a local holding the opaque handle
word), and `await self.c` where the handle was stored in a field by
`__init__`, must compile and run through the C++20-coroutine backend --
not be refused whole-module. The callee awaits `asyncio.sleep(0)`
internally, so the handle genuinely suspends and is resumed through the
scheduler; returning a cached/eager value would not pass.
"""
import os
import subprocess

os.environ.setdefault('MOJO_CORO', 'cpp')

from test_regress_codegen_async_with_aenter_boxed import _build_async_program
from exec_budget import RUN_TIMEOUT_S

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


def test_await_local_held_handle():
    src = r'''
import asyncio

async def inner() -> Int:
    await asyncio.sleep(0)
    return 7

async def outer() -> Int:
    c = inner()
    return await c

def main():
    print(asyncio.run(outer()))
'''
    try:
        exe = _build_async_program(src)
        r = subprocess.run([exe], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
        check('await of a local-held coroutine handle compiles and runs',
              r.returncode == 0, f'rc={r.returncode} stderr={r.stderr} stdout={r.stdout}')
        check('await of a local-held handle yields the callee result',
              r.stdout == '7\n', repr(r.stdout))
    except Exception as e:
        check('await of a local-held coroutine handle compiles and runs', False, f'exception: {e}')
        check('await of a local-held handle yields the callee result', False, 'skipped due to previous failure')


def test_await_field_held_handle():
    src = r'''
import asyncio

async def inner() -> Int:
    await asyncio.sleep(0)
    return 9

class Holder:
    def __init__(self):
        self.c = inner()
    async def get(self) -> Int:
        return await self.c

async def main_co() -> Int:
    var h = Holder()
    return await h.get()

def main():
    print(asyncio.run(main_co()))
'''
    try:
        exe = _build_async_program(src)
        r = subprocess.run([exe], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
        check('await of a field-held coroutine handle compiles and runs',
              r.returncode == 0, f'rc={r.returncode} stderr={r.stderr} stdout={r.stdout}')
        check('await of a field-held handle yields the callee result',
              r.stdout == '9\n', repr(r.stdout))
    except Exception as e:
        check('await of a field-held coroutine handle compiles and runs', False, f'exception: {e}')
        check('await of a field-held handle yields the callee result', False, 'skipped due to previous failure')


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
