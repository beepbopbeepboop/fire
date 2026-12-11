"""Regression: a method call on an UNTYPED parameter inside a coroutine body
must not lower to the literal `0`.

`async def use(h): async with h.make(True): ...` -- `h` is an unannotated
parameter, so its declared ctype is the int64_t word and the opaque-scalar
stub in `_cpx_call_member` answered `(int64_t)(0)` for `h.make(True)`. The
manager was therefore a null word at run time: `__aenter__`/`__aexit__` ran
on 0 and the body ran with no real manager.

The fix resolves the call by its UNIQUE OWNER: when exactly one compiled
struct defines `make`, the call is `Driver_make(<h as Driver *>, ...)`, the
same call a typed receiver lowers to. When several structs define it, the
shape is refused with a named reason. Never a silent `0`.

Checks:
  - compile-only: the untyped `h.make(True)` lowers to the owner's C symbol,
    and the manager temp is never assigned the literal `0`;
  - compile-only: two owners of `make` are refused, not lowered to `0`;
  - build-and-RUN: the compiled program's stdout equals CPython's.

Run:  python3 test_regress_codegen_coro_untyped_param_method_call.py
"""
import os
import re
import subprocess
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

class Driver:
    def make(self, k):
        return Base()

async def use(h):
    async with h.make(True):
        print("body")
'''

# Two structs each define `make`: the untyped receiver has no single owner.
AMBIGUOUS_SRC = '''
class Base:
    async def __aenter__(self):
        return self

    async def __aexit__(self, a, b, c):
        return False

class Driver:
    def make(self, k):
        return Base()

class Other:
    def make(self, k):
        return Base()

async def use(h):
    async with h.make(True):
        print("body")
'''

RUN_SRC = '''import asyncio

class Base:
    async def __aenter__(self):
        print("enter")
        return self

    async def __aexit__(self, a, b, c):
        print("exit")
        return False

class Driver:
    def make(self, k):
        print("make")
        return Base()

async def use(h):
    async with h.make(True):
        print("body")

def main():
    d = Driver()
    asyncio.run(use(d))
'''


def _lower(src):
    return gimple_codegen.compile_to_gimple_with_cpp(
        src, do_imports=False, filename='untyped_recv.py')


def test_untyped_receiver_resolves_to_unique_owner():
    try:
        _c, cpp = _lower(SRC)
    except Exception as e:
        check('untyped receiver: compiles', False,
              re.sub(r'\s+', ' ', str(e))[:300])
        return
    check('untyped receiver: compiles', True)
    zero = re.findall(r'_mg_acm_\d+ = \(int64_t\)\(0\);', cpp)
    check('untyped receiver: manager temp is never the literal 0',
          not zero, f'found {zero}')
    check('untyped receiver: lowers to the unique owner Driver_make',
          'Driver_make(' in cpp)


def test_ambiguous_untyped_receiver_is_refused_not_zero():
    try:
        _c, cpp = _lower(AMBIGUOUS_SRC)
    except Exception as e:
        msg = re.sub(r'\s+', ' ', str(e))
        check('ambiguous untyped receiver: refused with a named reason',
              'make' in msg and ('owner' in msg or 'ambiguous' in msg),
              msg[:300])
        return
    zero = re.findall(r'_mg_acm_\d+ = \(int64_t\)\(0\);', cpp)
    check('ambiguous untyped receiver: refused (not lowered to 0)',
          False, f'compiled instead; manager zero assignments={zero}')


def test_untyped_receiver_run_matches_cpython():
    """Build and RUN; stdout must equal CPython's (enter, body, exit)."""
    from test_gimple_async_runner import _build_async_program
    from exec_budget import RUN_TIMEOUT_S
    name = 'untyped receiver: RUN matches CPython'
    try:
        want = subprocess.run([sys.executable, '-c', RUN_SRC + '\nmain()\n'],
                              capture_output=True, text=True,
                              timeout=RUN_TIMEOUT_S)
        if want.returncode != 0:
            check(name, False, f'CPython rejected the case: {want.stderr}')
            return
        exe = _build_async_program(RUN_SRC)
        got = subprocess.run([exe], capture_output=True, timeout=RUN_TIMEOUT_S)
        out = got.stdout.decode()
        check(name, out == want.stdout,
              f'expected {want.stdout!r}, got {out!r} '
              f'(rc={got.returncode}, stderr={got.stderr[:300]!r})')
    except Exception as e:
        check(name, False, f'{e}')


def run_all():
    test_untyped_receiver_resolves_to_unique_owner()
    test_ambiguous_untyped_receiver_is_refused_not_zero()
    test_untyped_receiver_run_matches_cpython()
    print(f'\nResults: {_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    sys.exit(0 if run_all() else 1)
