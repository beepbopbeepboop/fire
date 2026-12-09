"""Regression: `await` inside a `finally:` block of a compiled `async def`.

Covers part 5 of the CODEGEN_contextlib_aexit_dynamic_await_on_async_generator
split (the awaiting-finally case; that part's doc was deleted with its fix).

An awaiting finally cannot live in the RAII `_MojoScopeExit` guard (a
destructor is not a coroutine), so its body is lowered onto every exit path
of the try statement instead. This program exercises the three exits that
matter: a `return` from the try block (the return value must survive the
suspension inside the finally), an exception unwinding through the finally
(the exception must still reach the caller's handler), and fallthrough.

Expected stdout: `5\\n1\\n5\\ncaught\\n` (the first `5` and `1` come from
`normal()`, the second `5` and `caught` from `guard()`).
"""
import subprocess
import sys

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


PROGRAM = r'''
import asyncio

async def inner() -> Int:
    await asyncio.sleep(0)
    return 5

async def normal() -> Int:
    try:
        return 1
    finally:
        v = await inner()
        print(v)

async def unwinding():
    try:
        raise ValueError("boom")
    finally:
        v = await inner()
        print(v)

async def guard() -> Int:
    try:
        await unwinding()
    except ValueError:
        print("caught")
    return 0

def main():
    print(asyncio.run(normal()))
    asyncio.run(guard())
'''


def test_await_in_finally_runs_on_return_and_unwind():
    expected = '5\n1\n5\ncaught\n'
    try:
        exe = _build_async_program(PROGRAM)
    except Exception as e:
        check('await in finally compiles', False, f'exception: {e}')
        check('await in finally runs with the expected output', False,
              'skipped due to previous failure')
        return
    check('await in finally compiles', True)
    r = subprocess.run([exe], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
    check('await in finally program exits 0', r.returncode == 0,
          f'rc={r.returncode} stderr={r.stderr} stdout={r.stdout}')
    check('await in finally output is exact', r.stdout == expected,
          f'expected {expected!r} got {r.stdout!r}')


EDGE_PROGRAM = r"""
import asyncio

async def inner() -> Int:
    await asyncio.sleep(0)
    return 5

async def boom_in_fin() -> Int:
    try:
        return 1
    finally:
        await inner()
        raise ValueError("fin")

async def handler_ret() -> Int:
    try:
        raise ValueError("x")
    except ValueError:
        return 7
    finally:
        v = await inner()
        print(v)

async def loop_inside() -> Int:
    try:
        for i in range(3):
            if i == 1:
                break
        return i
    finally:
        await inner()

async def fallthrough():
    try:
        print("body")
    finally:
        await inner()
        print("fin")

async def catch_all() -> Int:
    try:
        await boom_in_fin()
    except ValueError:
        print("caught fin")
    return 0

def main():
    print(asyncio.run(handler_ret()))
    print(asyncio.run(loop_inside()))
    asyncio.run(fallthrough())
    asyncio.run(catch_all())
"""


def test_await_in_finally_handler_return_loop_and_raise():
    # A return from an except handler, a return with a break inside a loop
    # in the try block, fallthrough, and an exception raised by the awaiting
    # finally on the return path (the finally must not run a second time).
    expected = '5\n7\n1\nbody\nfin\ncaught fin\n'
    try:
        exe = _build_async_program(EDGE_PROGRAM)
    except Exception as e:
        check('await in finally: handler/loop/raise program compiles', False, f'exception: {e}')
        check('await in finally: handler/loop/raise output is exact', False,
              'skipped due to previous failure')
        return
    check('await in finally: handler/loop/raise program compiles', True)
    r = subprocess.run([exe], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
    check('await in finally: handler/loop/raise output is exact',
          r.returncode == 0 and r.stdout == expected,
          f'rc={r.returncode} expected {expected!r} got {r.stdout!r} stderr={r.stderr}')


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
