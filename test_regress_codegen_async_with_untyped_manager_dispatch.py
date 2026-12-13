"""Regression: `async with` on a manager whose static type is UNKNOWN must run
the `__aenter__`/`__aexit__` of the manager's RUNTIME class.

`make()` is unannotated, so `async with h.make():` has no struct type to pick
the unit with. Two classes each define `__aexit__` (Sub overrides Base), so the
unqualified name is ambiguous. The lowering used to take the FIRST registered
`__aexit__` in dict order (Base's) and silently awaited it for a Sub manager.
Refusing the shape was the interim fix; the real behaviour is dispatch on the
manager's type tag: each candidate class's own unit runs for that class.

Two checks:
  - compile-only: the shape compiles, reads the tag, and no longer awaits a
    single fixed Base unit unconditionally;
  - build-and-RUN: the compiled program's stdout equals CPython's, for a Sub
    manager AND a Base manager, so the override is what runs for Sub and the
    base method for Base.

Run:  python3 test_regress_codegen_async_with_untyped_manager_dispatch.py
"""
import os
import re
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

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


SRC = '''
class Base:
    async def __aenter__(self):
        return self

    async def __aexit__(self, a, b, c):
        return False

class Sub(Base):
    async def __aexit__(self, a, b, c):
        return True

class Driver:
    def make(self, k):
        if k:
            return Sub()
        return Base()

    async def run(self, k):
        async with self.make(k):
            pass
'''

RUN_SRC = '''import asyncio

class Base:
    async def __aenter__(self):
        print("enter")
        return self

    async def __aexit__(self, a, b, c):
        print("base exit")
        return False

class Sub(Base):
    async def __aexit__(self, a, b, c):
        print("sub exit")
        return True

class Driver:
    def make(self, k):
        if k:
            return Sub()
        return Base()

async def use_sub():
    d = Driver()
    async with d.make(True):
        print("body")

async def use_base():
    d = Driver()
    async with d.make(False):
        print("body")

def main():
    asyncio.run(use_sub())
    asyncio.run(use_base())
'''


def test_untyped_manager_dispatches_on_runtime_class():
    try:
        _c, cpp = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, do_imports=False, filename='untyped_with.py')
    except Exception as e:
        msg = re.sub(r'\s+', ' ', str(e))
        check('untyped async-with: compiles', False, msg[:300])
        return
    check('untyped async-with: compiles', True)
    check('untyped async-with: reads the manager class tag',
          'mojo_read_type_tag_safe' in cpp)
    arms = re.findall(r'_mg_atag_\d+ == (\d+)\)', cpp)
    # One arm per owning class on EACH exit path (normal fallthrough and
    # the exception path's __aexit__ dispatch are separate emissions of
    # the same table since contextlib inner part13), so the invariant is
    # the distinct tag set, not a literal arm count.
    check('untyped async-with: one __aexit__ arm per owning class (Base and Sub)',
          len(set(arms)) == 2 and len(arms) >= 2,
          f'arms={arms}')


def test_untyped_manager_run_matches_cpython():
    """Build and RUN the program; its stdout must equal CPython's. Sub's
    override must run for a Sub manager, Base's exit for a Base manager."""
    from test_gimple_async_runner import _build_async_program
    from exec_budget import run_captured
    name = 'untyped async-with: RUN matches CPython (runtime class decides __aexit__)'
    try:
        want = run_captured([sys.executable, '-c', RUN_SRC + '\nmain()\n'])
        if want.returncode != 0:
            check(name, False, f'CPython rejected the case: {want.stderr}')
            return
        exe = _build_async_program(RUN_SRC)
        got = run_captured([exe], text=False)
        out = got.stdout.decode()
        check(name, out == want.stdout,
              f'expected {want.stdout!r}, got {out!r} '
              f'(rc={got.returncode}, stderr={got.stderr[:300]!r})')
    except Exception as e:
        check(name, False, f'{e}')


def run_all():
    test_untyped_manager_dispatches_on_runtime_class()
    test_untyped_manager_run_matches_cpython()
    print(f'\nResults: {_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
