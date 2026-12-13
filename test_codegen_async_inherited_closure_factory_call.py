"""Regression: calling an INHERITED closure-returning method inside a
compiled coroutine body (contextlib inner part10).

The real Lib/contextlib.py layout is a hierarchy: `AsyncContextDecorator`
defines `_recreate_cm` (returning `self`) and `__call__` (returning the
nested `async def inner`), while the `__aenter__`/`__aexit__` protocol lives
on a SUBCLASS. Applying such a decorator — `d(foo)` (or `d.__call__(foo)`)
where `d`'s struct is the subclass and `__call__` is inherited — refused in
the caller (`main_co`: only await ... is supported, got CallExpr): the
assignment `decorated = d(foo)` was not typed as a callable WORD local, so
`await decorated(...)` had no resolvable callee.

Root cause: `_closure_returning_methods` (mojo/middle/infra_infer.py) was
keyed by the DECLARING struct only — `(AsyncContextDecorator, __call__)` —
while `_cpp_method_call_returns_closure` looks up the RECEIVER's struct
`(Dec, __call__)`. Part7 fixed the emission/static-typing arms for a
`__call__` the receiver's own class defines; the assignment-typing arm
never learned inheritance. The builder now also registers a subclass key
when the subclass's MRO resolves the method to that same declaring body
(the `_gmp_find_method` pattern module_gen already uses for generator
methods): an override in the subclass shadows the base factory and gets
no inherited key.

Built with the same harness as test_regress_codegen_async_with_aenter_boxed.py.
"""
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured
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


def _run(name, src, expected):
    try:
        exe = _build_async_program(src)
    except Exception as e:
        check(f'{name}: compiles', False, f'{e}')
        return
    check(f'{name}: compiles', True)
    r = run_captured([exe], text=True)
    check(f'{name}: runs cleanly', r.returncode == 0,
          f'rc={r.returncode} stderr={r.stderr[:300]}')
    check(f'{name}: stdout', r.stdout == expected,
          f'got {r.stdout!r}, want {expected!r}')


CONTEXTLIB_SHAPE_HEAD = '''import asyncio

class AsyncDec:
    def _recreate_cm(self):
        return self
    def __call__(self, func):
        async def inner(*args, **kwds):
            async with self._recreate_cm():
                return await func(*args, **kwds)
        return inner

class Dec(AsyncDec):
    async def __aenter__(self):
        print("enter")
        return self
    async def __aexit__(self, exc_type, exc, tb):
        print("exit")
        return False

async def foo(a, b):
    print("foo", a, b)
    return a + b
'''


def test_inherited_dunder_call_instance_spelling():
    _run('inherited __call__ (instance spelling)', CONTEXTLIB_SHAPE_HEAD + '''
async def main_co():
    d = Dec()
    decorated = d(foo)
    v = await decorated(20, 22)
    print("value", v)

def main():
    asyncio.run(main_co())
''', 'enter\nfoo 20 22\nexit\nvalue 42\n')


def test_inherited_dunder_call_member_spelling():
    _run('inherited __call__ (member spelling)', CONTEXTLIB_SHAPE_HEAD + '''
async def main_co():
    d = Dec()
    decorated = d.__call__(foo)
    v = await decorated(20, 22)
    print("value", v)

def main():
    asyncio.run(main_co())
''', 'enter\nfoo 20 22\nexit\nvalue 42\n')


def test_inherited_factory_two_levels_down():
    _run('inherited __call__ via two subclass levels', CONTEXTLIB_SHAPE_HEAD + '''
class GrandDec(Dec):
    pass

async def main_co():
    d = GrandDec()
    decorated = d(foo)
    v = await decorated(20, 22)
    print("value", v)

def main():
    asyncio.run(main_co())
''', 'enter\nfoo 20 22\nexit\nvalue 42\n')


def test_inherited_regular_factory_method():
    _run('inherited regular closure factory', '''import asyncio

class Base:
    def make(self, func):
        async def inner(a, b):
            return await func(a, b)
        return inner

class Sub(Base):
    pass

async def foo(a, b):
    return a + b

async def main_co():
    d = Sub()
    decorated = d.make(foo)
    v = await decorated(20, 22)
    print(v)

def main():
    asyncio.run(main_co())
''', '42\n')


def test_inherited_factory_via_self():
    _run('inherited factory called through self', '''import asyncio

class Base:
    def make(self, func):
        async def inner(a, b):
            return await func(a, b)
        return inner

class Sub(Base):
    async def run(self, func, a, b):
        decorated = self.make(func)
        return await decorated(a, b)

async def foo(a, b):
    return a + b

async def main_co():
    d = Sub()
    v = await d.run(foo, 20, 22)
    print(v)

def main():
    asyncio.run(main_co())
''', '42\n')


def test_subclass_override_shadows_base_factory():
    # The subclass's own non-closure __call__ must win: result is an int,
    # never dispatched as the base class's closure.
    _run('subclass __call__ override returning int', '''import asyncio

class Base:
    def __call__(self, func):
        async def inner(a, b):
            return await func(a, b)
        return inner

class Sub(Base):
    def __call__(self, x):
        return x + 1

async def foo(a, b):
    return a + b

async def main_co():
    c = Sub()
    v = c(41)
    print(v)

def main():
    asyncio.run(main_co())
''', '42\n')


def run_all():
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
            except Exception as e:
                check(name, False, f'exception: {e}')
    print(f'\n{_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
