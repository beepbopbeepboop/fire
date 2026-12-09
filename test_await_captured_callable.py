"""Awaiting a nested `async def` that CAPTURES enclosing variables, end to end
on the C++20 coroutine path (MOJO_CORO=cpp).

The shape is contextlib's `_create_async_cb_wrapper` family reduced to its
core: an async function defines a nested `async def` that reads free variables
of the enclosing function, and awaits it. Before this was fixed the nested
unit was compiled as a stand-alone coroutine with no capture parameters, so
its free names read as the literal 0 and the program printed `(null) 0`,
silently. Each expected output below is what CPython prints for the same
program.

Built and run through test_gimple_async_runner's real harness
(`_build_async_program`), so the generated C++ is compiled by g++ and linked
against the async runtime, exactly as every other async runner case.

Run:  python3 test_await_captured_callable.py
"""

import os

os.environ['MOJO_CORO'] = 'cpp'

import test_gimple_async_runner as R


def run_tests():
    # A captured string and a captured int, read by a nested def that awaits
    # a module-level async function.
    R.test_async_stdout("nested await reads captured str + int", """
import asyncio

async def on_exit(tag, n):
    print(tag, n)

async def run_cb(a, b):
    async def _ex(exc_type, exc, tb):
        await on_exit(a, b)
    await _ex(None, None, None)

async def run_one():
    await run_cb("exited", 7)

def main():
    asyncio.run(run_one())
""", "exited 7\n")

    # Two captures of different enclosing variables, both read by the nested
    # def's own await call.
    R.test_async_stdout("nested await reads two captured values", """
import asyncio

async def show(tag, n, m):
    print(tag, n, m)

async def run_cb(tag, n):
    async def _ex(exc_type, exc, tb):
        await show(tag, n, n + 1)
    await _ex(1, 2, 3)

async def run_one():
    await run_cb("exited", 7)

def main():
    asyncio.run(run_one())
""", "exited 7 8\n")

    # A single integer capture: the nested unit must receive it, not 0.
    R.test_async_stdout("nested await reads a captured int", """
import asyncio

async def show(n):
    print(n)

async def run_cb(n):
    async def _ex(exc_type, exc, tb):
        await show(n)
    await _ex(1, 2, 3)

async def run_one():
    await run_cb(7)

def main():
    asyncio.run(run_one())
""", "7\n")

    # The shape that motivates the bug: a captured CALLABLE awaited inside the
    # nested def, with integer arguments (the dynamic-call packing carries
    # integer words faithfully).
    R.test_async_stdout("captured callable awaited with int args", """
import asyncio

async def on_exit(tag, n):
    print(tag, n)

async def run_cb(callback, a, b):
    async def _exit_wrapper(exc_type, exc, tb):
        await callback(a, b)
    await _exit_wrapper(None, None, None)

async def run_one():
    await run_cb(on_exit, 5, 7)

def main():
    asyncio.run(run_one())
""", "5 7\n")

    # Honest refusal, not a miscompile: a captured callable called with a
    # STRING argument. The dynamic-call packing does not carry strings yet
    # (bugs/CODEGEN_dyn_call_string_argument_packing.md), so the module must be
    # refused at compile time instead of printing a wrong value. The refusal
    # comes from the module-wide unhandled-async net, which is the generic
    # message asserted here.
    R.test_async_build_refused("captured callable awaited with str arg is refused, not miscompiled", """
import asyncio

async def on_exit(tag, n):
    print(tag, n)

async def run_cb(callback, a, b):
    async def _exit_wrapper(exc_type, exc, tb):
        await callback(a, b)
    await _exit_wrapper(None, None, None)

async def run_one():
    await run_cb(on_exit, "exited", 7)

def main():
    asyncio.run(run_one())
""", "cannot compile module")

    print(f"\n{R._PASS} passed, {R._FAIL} failed")
    if R._FAIL:
        raise SystemExit(1)


if __name__ == '__main__':
    run_tests()
