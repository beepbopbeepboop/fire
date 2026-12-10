"""Regression: calling a struct instance through `__call__` inside a
compiled coroutine body (contextlib inner part7).

`d(foo)` where `d` is a declared struct-pointer local refused as an
"unresolved callee" — no arm of `_cpx_call_ident` resolved an
instance call through the type's `__call__` method. The instance
spelling now resolves exactly like the member spelling
`d.__call__(foo)` everywhere it matters:

- emission: the struct-pointer-local method-call arm's emission
  (receiver + padded/packed args) with `__call__` as the member;
- assignment typing: a closure-returning `__call__` binds its result
  as a callable WORD local (the `_cpp_method_call_returns_closure`
  arm the member spelling already took), so `await decorated(...)`
  dispatches through `mojo_dyn_call`;
- static typing: `_infer_simple_expr_ctype` and
  `_cpp_expr_static_ctype` answer `__call__`'s return type, never
  the receiver's struct type.

The nested-inner decorator shape (`AsyncContextDecorator.__call__`
returning an async `inner`) therefore runs end-to-end in BOTH
spellings, and a non-closure `__call__` returning an int types its
result local as that int. (The variadic-`inner` spelling
`async def inner(*args, **kwds)` still fails at run time in BOTH
spellings — its closure trampoline is a bound method the positional
dispatcher misfeeds; that is inner part8, filed separately.)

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


def _e2e_program(call_expr):
    return '''import asyncio

class Ctx:
    async def __aenter__(self):
        return self
    async def __aexit__(self, exc_type, exc, tb):
        return False

class Dec:
    def _recreate_cm(self):
        return Ctx()
    def __call__(self, func):
        async def inner(a, b):
            async with self._recreate_cm():
                return await func(a, b)
        return inner

async def foo(a, b):
    return a + b

async def main_co():
    d = Dec()
    decorated = %s
    v = await decorated(20, 22)
    print(v)

def main():
    asyncio.run(main_co())
''' % call_expr


COUNTER = '''import asyncio

class Counter:
    def __call__(self, x):
        return x + 1

async def main_co():
    c = Counter()
    v = c(41)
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


def test_async_body_calls_instance_dunder_call():
    _run_program('instance __call__ e2e', _e2e_program('d(foo)'), '42\n')


def test_async_body_calls_member_dunder_call():
    _run_program('member __call__ e2e', _e2e_program('d.__call__(foo)'), '42\n')


def test_async_body_instance_call_nonclosure_result():
    _run_program('instance __call__ int result', COUNTER, '42\n')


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
