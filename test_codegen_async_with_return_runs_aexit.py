"""Regression: `return` inside a compiled `async with` body runs `__aexit__`
before the value is delivered (contextlib inner part9).

The async-with lowering appended its `co_await __aexit__` after the body
statements, so a body `return` (which lowers to `co_return`) made that line
dead code: the manager's cleanup never ran on the return path. Real shape:
Lib/contextlib.py's `inner()` body is literally `return await func(...)`
inside `async with self._recreate_cm():`.

The fix rewrites each body `co_return` to stash the value, set a pending
flag and goto a shared tail that awaits `__aexit__` and only then
`co_return`s; the body is emitted inside its own block when it carries a
return so the goto cannot cross a through-finally `auto` temporary's
initialization. A `break`/`continue` that would leave the body for a loop
outside it is refused honestly (the same discipline as a jump out of an
awaiting try/finally), via the async-with registering as an
awaiting-finally region during body lowering.

Built with the same harness as test_regress_codegen_async_with_aenter_boxed.py.
"""
import os
import subprocess
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

from test_regress_codegen_async_with_aenter_boxed import _build_async_program
from exec_budget import run_captured  # noqa: E402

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


HEAD = r'''import asyncio

class Ctx:
    async def __aenter__(self):
        print("enter")
        return self
    async def __aexit__(self, exc_type, exc, tb):
        print("exit")
        return False

'''


def _run(name, src, expected):
    try:
        exe = _build_async_program(src)
        r = run_captured([exe],  text=True)
        check(name, r.returncode == 0 and r.stdout == expected,
              f'rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr[:200]!r}')
    except Exception as e:
        check(name, False, f'exception: {e}')


def test_return_value_runs_aexit():
    _run("return <value> inside async with runs __aexit__", HEAD + r'''
async def main_co():
    async with Ctx():
        print("body")
        return 42

async def runner():
    v = await main_co()
    print("value", v)

def main():
    asyncio.run(runner())
''', "enter\nbody\nexit\nvalue 42\n")


def test_return_await_runs_aexit():
    _run("return await <call> inside async with runs __aexit__", HEAD + r'''
async def foo():
    print("foo")
    return 7

async def main_co():
    async with Ctx():
        return await foo()

async def runner():
    v = await main_co()
    print("value", v)

def main():
    asyncio.run(runner())
''', "enter\nfoo\nexit\nvalue 7\n")


def test_fallthrough_unchanged():
    _run("fallthrough still runs __aexit__ exactly once", HEAD + r'''
async def main_co():
    async with Ctx():
        print("body")
    print("after")

def main():
    asyncio.run(main_co())
''', "enter\nbody\nexit\nafter\n")


def test_nested_async_with_return():
    _run("return inside nested async with runs both __aexit__s", HEAD + r'''
async def main_co():
    async with Ctx():
        async with Ctx():
            print("body")
            return 42

async def runner():
    v = await main_co()
    print("value", v)

def main():
    asyncio.run(runner())
''', "enter\nenter\nbody\nexit\nexit\nvalue 42\n")


def test_return_in_either_branch():
    _run("return in either if-branch runs __aexit__ with that value", HEAD + r'''
async def main_co(flag):
    async with Ctx():
        if flag:
            print("yes")
            return 3
        print("no")
        return 4

async def runner():
    v = await main_co(True)
    print("value", v)
    v = await main_co(False)
    print("value", v)

def main():
    asyncio.run(runner())
''', "enter\nyes\nexit\nvalue 3\nenter\nno\nexit\nvalue 4\n")


def test_break_inside_loop_in_body():
    _run("break targeting a loop inside the body still works", HEAD + r'''
async def main_co():
    async with Ctx():
        for i in range(5):
            print("i", i)
            if i == 1:
                break
        print("afterloop")
    print("done")

def main():
    asyncio.run(main_co())
''', "enter\ni 0\ni 1\nafterloop\nexit\ndone\n")


def test_inner_shape_end_to_end():
    _run("contextlib inner shape (split-bound factory) runs __aexit__ on return",
         HEAD + r'''
class Dec:
    def _recreate_cm(self):
        return Ctx()
    def __call__(self, func):
        async def inner(*args, **kwds):
            async with self._recreate_cm():
                return await func(*args, **kwds)
        return inner

async def foo(a, b):
    print("foo", a, b)
    return a + b

async def main_co():
    d = Dec()
    decorated = d(foo)
    v = await decorated(20, 22)
    print("value", v)

def main():
    asyncio.run(main_co())
''', "enter\nfoo 20 22\nexit\nvalue 42\n")


def test_break_leaving_async_with_refused():
    import gimple_codegen
    src = HEAD + r'''
async def main_co():
    for i in range(5):
        async with Ctx():
            print("i", i)
            break
    print("done")

def main():
    asyncio.run(main_co())
'''
    try:
        gimple_codegen.compile_to_gimple_with_cpp(src, filename='break_out.mojo')
        check("break leaving async with is refused", False, "compiled without refusal")
    except Exception as e:
        check("break leaving async with is refused",
              'Unsupported shape' in str(e), f'{str(e)[:200]}')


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
