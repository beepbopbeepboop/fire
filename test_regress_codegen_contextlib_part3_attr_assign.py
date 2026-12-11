"""Regression (contextlib exit-wrapper part3): an attribute assignment target
(`obj.attr = value`) inside a compiled coroutine body. Lib/contextlib.py's
_AsyncGeneratorContextManager.__aexit__ and AsyncExitStack.__aexit__ both do
this (e.g. `new_exc.__context__ = old_exc`, `value.__traceback__ = tb`); before
the fix the coroutine was refused with "only a plain identifier assignment
target is supported".

Two checks:

  - COMPILE: the cpp coroutine backend accepts the coroutine (no "cannot
    compile module" refusal) and emits a co_await.
  - RUN: one real executable is built (gcc -fgimple, g++ -std=c++20, both
    runtimes) and compared with CPython on a program that writes a field of a
    class instance from inside a coroutine and reads it back afterwards. This
    is the half a compile-only check cannot see: the lowering goes through the
    runtime's cross-module struct-reflection setter (`mojo_setattr_any`,
    registered per module by `_mojo_try_setattr`), so a write that reached
    only the per-object side table — or a registration that never ran —
    compiles just as cleanly and prints the STALE field value.

Run:  python3 test_regress_codegen_contextlib_part3_attr_assign.py
"""
import os
import subprocess
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

SRC = r'''class Box:
    pass

async def tick():
    pass

async def set_tb(o, v):
    await tick()
    o.a = v
    return 0

def main():
    pass
'''

# The write must land on the instance's REAL field (the compiled read of
# `b.a` in `main` reads the struct field, not `mojo_setattr`'s side table):
# 42 is the value the coroutine wrote, 1 is what the constructor left there.
RUN_SRC = r'''import asyncio

class Box:
    def __init__(self):
        self.a = 1

async def tick():
    pass

async def set_a(o, v):
    await tick()
    o.a = v
    return 0

def main():
    b = Box()
    asyncio.run(set_a(b, 42))
    print(b.a)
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


def test_attr_assign_target_in_coroutine_compiles():
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            SRC, filename='attr_assign.mojo')
    except Exception as e:
        check('attribute assignment target in a coroutine body compiles', False,
              f'exception: {e}')
        return
    check('attribute assignment target in a coroutine body compiles',
          bool(cpp_code) and 'co_await' in cpp_code and
          'plain identifier assignment target' not in cpp_code,
          f'cpp_len={len(cpp_code or "")}')


def test_attr_assign_target_runs():
    """Build and RUN the write through the runtime setter, compared with
    CPython: the coroutine's `o.a = v` must reach `Box`'s real field."""
    from test_gimple_async_runner import _build_async_program
    from exec_budget import RUN_TIMEOUT_S
    name = 'attribute assignment target in a coroutine body runs'
    try:
        # The compiled path treats a top-level `def main()` as the program
        # ENTRYPOINT, so RUN_SRC does not call it; CPython needs the call.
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
