"""Constructing an IMPORTED stdlib class inside a compiled coroutine body
(MOJO_CORO=cpp).

The residual of bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md
once the `_exit_wrapper` shape landed (test_await_captured_callable.py): a
coroutine that does `AsyncExitStack()` with `AsyncExitStack` imported from
`contextlib` is refused with

    call to unresolved callee 'AsyncExitStack(...)' is not supported in a
    compiled generator/coroutine body

because the call resolves to neither a builtin, a same-module function, a
same-module struct constructor, nor a declared callable-value local. The
same-module constructor case is already supported; this test covers the
cross-module one.

Each expected output is what CPython prints for the same program.

Run:  python3 test_await_imported_class_ctor.py
"""

import os

os.environ['MOJO_CORO'] = 'cpp'

import test_gimple_async_runner as R


def run_tests():
    R.test_async_stdout("imported AsyncExitStack constructed in coroutine body", """
import asyncio
from contextlib import AsyncExitStack

async def on_exit(tag, code):
    print("exited", tag, code)

async def run_one():
    async with AsyncExitStack() as stack:
        stack.push_async_callback(on_exit, "x", 7)
        print("body")

def main():
    asyncio.run(run_one())
""", "body\nexited x 7\n")

    print(f"\n{R._PASS} passed, {R._FAIL} failed")
    if R._FAIL:
        raise SystemExit(1)


if __name__ == '__main__':
    run_tests()
