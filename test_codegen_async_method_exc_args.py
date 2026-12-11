"""Regression: exception arguments to a directly-called async METHOD
are boxed at the impl call site (contextlib inner part6).

`await ctx.__aexit__(ValueError, None, None)` lowered the `ValueError`
class identifier to the None word `0`, so `typ is None` branched wrong
inside the callee; `ValueError("boom")` lowered to its raw message
string literal, which g++ rejects where the impl's `int64_t` parameter
expects a boxed word. Both now box the way the sync call path boxes
exception values: a class is a non-zero stable type word, an instance
is its boxed exc value.

The async-with *protocol* path is unaffected (it passes
compiler-generated exc words) and must not change spelling.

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


CLASS_ARG = '''import asyncio

class Ctx:
    async def __aexit__(self, typ, value, traceback):
        if typ is None:
            print("branch-none")
        else:
            print("branch-some")
        return False

async def main_co():
    ctx = Ctx()
    await ctx.__aexit__(ValueError, None, None)
    await ctx.__aexit__(None, None, None)

def main():
    asyncio.run(main_co())
'''

INSTANCE_ARG = '''import asyncio

class Ctx:
    async def __aexit__(self, typ, value, traceback):
        if typ is None:
            print("branch-none")
        else:
            print("branch-some")
        return False

async def main_co():
    ctx = Ctx()
    await ctx.__aexit__(ValueError, ValueError("boom"), None)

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


def test_exc_class_arg_boxes_nonzero():
    _run_program('exc class arg', CLASS_ARG, 'branch-some\nbranch-none\n')


def test_exc_instance_arg_boxes():
    _run_program('exc instance arg', INSTANCE_ARG, 'branch-some\n')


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
