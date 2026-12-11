"""Regression: an async METHOD calling a plain method on `self`
compiles and runs on the cpp coroutine backend.

An async method's unit signature carries `self` as an `int64_t` word
(the convention every protocol call site passes), while a plain struct
method's prototype takes `<Struct> *`. The self-call sites emitted the
bare word, which g++ rejects (`invalid conversion from 'int64_t' to
'Deco*'`); they now emit the same `(Struct *)(intptr_t)(self)` cast the
self-field read already used. Generator methods, whose `self` is a real
`<Struct> *` parameter, are unchanged.

Built with the same harness as test_regress_codegen_async_with_aenter_boxed.py.
"""
import os
import subprocess
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

from exec_budget import RUN_TIMEOUT_S
from test_regress_codegen_async_with_aenter_boxed import _build_async_program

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


SELF_METHOD_CALL = '''import asyncio

async def cb(a, b):
    return a + b

class Deco:
    def _recreate_cm(self):
        return self
    async def __aenter__(self):
        return self
    async def __aexit__(self, typ, value, traceback):
        return False
    async def inner(self, f, *args, **kwds):
        async with self._recreate_cm():
            return await f(*args, **kwds)

async def main_co():
    d = Deco()
    v = await d.inner(cb, 20, 22)
    print(v)

def main():
    asyncio.run(main_co())
'''

def _run_program(name, src, want_stdout):
    try:
        exe = _build_async_program(src)
    except Exception as e:
        check(f'{name}: compiles', False, f'{e}')
        return
    check(f'{name}: compiles', True)
    r = subprocess.run([exe], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
    check(f'{name}: runs cleanly', r.returncode == 0, f'rc={r.returncode} stderr={r.stderr[:300]}')
    check(f'{name}: stdout', r.stdout == want_stdout, f'got {r.stdout!r}, want {want_stdout!r}')


def test_async_method_calls_plain_method_on_self():
    _run_program('self method call', SELF_METHOD_CALL, '42\n')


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
