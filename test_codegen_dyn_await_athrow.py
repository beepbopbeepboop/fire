"""Regression: `await g.athrow(exc)` on a compiled async generator VALUE.

Part 4 of the contextlib `__aexit__` dynamic-await work (`await g.athrow(exc)`).
`athrow(exc)` must throw `exc` at the generator's current
suspension point: if the generator catches it and yields, the yielded value is
the await's result; if it propagates, the exception reaches the caller; if it
is already finished, StopAsyncIteration is raised. The three acceptance
programs below are the doc's, compiled AND run with exact stdout asserted.

Built with the same harness as test_codegen_dyn_await_aclose.py.
"""
import os
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

from exec_budget import run_captured, wall_timeout_lines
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


# 1. Catch-and-yield, exception constructor passed directly.
CATCH_AND_YIELD = '''
async def agen():
    try:
        yield 1
    except ValueError:
        yield 42
    yield 2

async def main_co() -> Int:
    g = agen()
    a = await anext(g)
    b = await g.athrow(ValueError("boom"))
    return b

def main():
    print(asyncio.run(main_co()))
'''

# 2. Held exception value (the shape contextlib's __aexit__ uses): the value
# is constructed first and passed by name, so it reaches the generator
# untagged and the generator's first typed handler matches it.
HELD_VALUE = '''
async def agen():
    try:
        yield 1
    except ValueError:
        yield 7

async def main_co() -> Int:
    g = agen()
    a = await anext(g)
    e = ValueError("boom")
    v = await g.athrow(e)
    return v

def main():
    print(asyncio.run(main_co()))
'''

# 2b. Caught and RETURNED: the generator's handler does not yield, it ends
# the generator, so the await raises StopAsyncIteration (CPython's rule for
# `athrow` into a generator that swallows the throw). This is the branch the
# already-finished case below does not cover: the resume path must consume
# the injected exception (clear `exc_pending`) even when the body then returns
# without staging a new one.
CAUGHT_AND_RETURNED = '''
async def agen():
    try:
        yield 1
    except ValueError:
        return
    yield 2

async def main_co() -> Int:
    g = agen()
    a = await anext(g)
    try:
        v = await g.athrow(ValueError("boom"))
    except StopAsyncIteration:
        print("stop")
    return 0

def main():
    asyncio.run(main_co())
'''

# 3. Propagation, then exhaustion: the generator has no handler, so the
# injected ValueError reaches the caller's except; a second athrow on the
# now-finished generator raises StopAsyncIteration.
PROPAGATE_AND_FINISH = '''
async def agen():
    yield 1

async def main_co() -> Int:
    g = agen()
    a = await anext(g)
    try:
        x = await g.athrow(ValueError("boom"))
    except ValueError:
        print("prop")
    try:
        y = await g.athrow(ValueError("boom"))
    except StopAsyncIteration:
        print("stop")
    return 0

def main():
    asyncio.run(main_co())
'''

# The generator is held in a struct field (`self.gen = agen()`) and thrown
# into from an async method through `self.gen`, with a held exception value.
FIELD_HELD = '''
async def agen():
    try:
        yield 1
    except ValueError:
        yield 7

class AGCM:
    def __init__(self):
        self.gen = agen()

    async def first(self) -> Int:
        a = await anext(self.gen)
        e = ValueError("boom")
        return await self.gen.athrow(e)

async def main_co() -> Int:
    h = AGCM()
    return await h.first()

def main():
    print(asyncio.run(main_co()))
'''


# A generator that was never started: athrow propagates the injected
# exception to the caller without running the body (CPython's behaviour),
# and the generator is then exhausted.
UNSTARTED = '''
async def agen():
    print("body ran")
    yield 1

async def main_co() -> Int:
    g = agen()
    try:
        v = await g.athrow(ValueError("boom"))
    except ValueError:
        print("propagated")
    try:
        x = await anext(g)
    except StopAsyncIteration:
        print("stop")
    return 0

def main():
    asyncio.run(main_co())
'''


def _prefix(src):
    return 'import asyncio\n' + src


def _run_program(name, src, want_stdout):
    try:
        exe = _build_async_program(_prefix(src))
    except Exception as e:
        check(f'{name}: compiles', False, f'{e}')
        return
    check(f'{name}: compiles', True)
    r = run_captured([exe])
    check(f'{name}: runs cleanly', r.returncode == 0, f'rc={r.returncode} stderr={r.stderr[:300]}')
    check(f'{name}: stdout', r.stdout == want_stdout, f'got {r.stdout!r}, want {want_stdout!r}')


def test_athrow_catch_and_yield_direct_constructor():
    _run_program('catch-and-yield', CATCH_AND_YIELD, '42\n')


def test_athrow_held_exception_value():
    _run_program('held value', HELD_VALUE, '7\n')


def test_athrow_caught_then_returned_is_stop_async_iteration():
    _run_program('caught then returned', CAUGHT_AND_RETURNED, 'stop\n')


def test_athrow_propagates_then_finished_is_stop_async_iteration():
    _run_program('propagate then stop', PROPAGATE_AND_FINISH, 'prop\nstop\n')


def test_athrow_on_field_held_generator_from_async_method():
    _run_program('field-held', FIELD_HELD, '7\n')


def test_athrow_on_unstarted_generator_propagates_without_running_body():
    _run_program('unstarted athrow', UNSTARTED, 'propagated\nstop\n')


def test_every_run_is_cpu_bounded():
    """No child run in this file may carry a wall `timeout=` (CPU-bound instead).

    A wall budget reads a loaded machine as a compile bug: a compiled program
    that executes in ~0.02 s CPU was reported as a timeout under the gate's load
    (bugs/hard/GATE_run_wall_budget_still_load_reachable.md). Every run goes
    through `exec_budget.run_captured`, bounded by CPU time. The AST walk is
    `exec_budget.wall_timeout_lines`, shared with the other pins.
    """
    import ast
    with open(os.path.abspath(__file__)) as f:
        wall = wall_timeout_lines(ast.parse(f.read()))
    check('every run is CPU-bounded', not wall,
          f'wall timeout= at line(s) {wall}; route the run through run_captured')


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
