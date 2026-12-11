"""Regression: `async with` over a manager whose `__aexit__` (or
`__aenter__`) is vararg compiles and runs on the cpp coroutine backend.

The protocol emission in `_cpw_async_with` always called the `__aexit__`
impl with three exc words `(mgr, 0, 0, 0)`. A vararg `__aexit__`
impl takes `(self, MojoList *)` — the packed exc tuple — so g++ rejected
the call ("too many arguments"). The emission is now signature-aware:
fixed slots consume the exc words in order, the `*exc` slot receives
them packed through the same `_cpp_async_star_list_expr` the direct-call
path uses, and a `**kw` slot receives an empty dict. Fixed-arity
emission text is unchanged.

The exception path through `async with` (body raises -> `__aexit__`
receives the exc, suppression honored) is unimplemented for every arity
in this lowering and is tracked separately; both programs here exit the
body normally.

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


VARARG_AEXIT = '''import asyncio

class Box:
    async def __aenter__(self):
        return self
    async def __aexit__(self, *exc_details):
        print("aexit", len(exc_details))
        return False

async def main_co():
    b = Box()
    async with b:
        print("body")
    print("done")

def main():
    asyncio.run(main_co())
'''

VARARG_AENTER = '''import asyncio

class Box:
    async def __aenter__(self, *args):
        print("aenter", len(args))
        return self
    async def __aexit__(self, typ, value, traceback):
        return False

async def main_co():
    b = Box()
    async with b:
        print("body")
    print("done")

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


def test_vararg_aexit_through_async_with():
    _run_program('vararg aexit', VARARG_AEXIT, 'body\naexit 3\ndone\n')


def test_vararg_aenter_through_async_with():
    _run_program('vararg aenter', VARARG_AENTER, 'aenter 0\nbody\ndone\n')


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
