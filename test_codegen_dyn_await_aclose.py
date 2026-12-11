"""Regression: `await g.aclose()` on a compiled async generator VALUE.

Part 3 of the contextlib `__aexit__` dynamic-await work (`await g.aclose()`).
`aclose()` must inject GeneratorExit at the generator's
current suspension point (so its `except GeneratorExit` body runs), let the
generator finish, and be a no-op on a closed or exhausted generator. A plain
frame destroy would skip the `except` body, so the acceptance program's
`closing` line is what proves real close semantics.

Built with the same harness as test_codegen_dyn_await_anext.py.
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


ACCEPTANCE = '''
async def agen():
    try:
        yield 1
        yield 2
    except GeneratorExit:
        print("closing")
        raise

async def main_co() -> Int:
    g = agen()
    v = await anext(g)
    await g.aclose()
    await g.aclose()
    return v

def main():
    print(asyncio.run(main_co()))
'''

# A generator that was never started: closing it must not run its body, and
# the generator is then exhausted.
NEVER_STARTED = '''
async def agen():
    print("body ran")
    yield 1

async def main_co() -> Int:
    g = agen()
    await g.aclose()
    try:
        x = await anext(g)
    except StopAsyncIteration:
        return 99
    return 0

def main():
    print(asyncio.run(main_co()))
'''


# The generator is held in a struct field (`self.gen = agen()`) and closed from
# an async method through `self.gen`: the same close, reached through the record.
FIELD_HELD_ACLOSE = '''
async def agen():
    try:
        yield 1
        yield 2
    except GeneratorExit:
        print("closing")
        raise

class AGCM:
    def __init__(self):
        self.gen = agen()

    async def first(self) -> Int:
        v = await anext(self.gen)
        await self.gen.aclose()
        return v

async def main_co() -> Int:
    h = AGCM()
    return await h.first()

def main():
    print(asyncio.run(main_co()))
'''

# A generator whose cleanup yields instead of finishing: real Python raises
# RuntimeError from aclose(), and the generator is not silently closed.
YIELDS_DURING_CLOSE = '''
async def agen():
    try:
        yield 1
    except GeneratorExit:
        yield 2

async def main_co() -> Int:
    g = agen()
    v = await anext(g)
    try:
        await g.aclose()
    except RuntimeError:
        return v + 40
    return 0

def main():
    print(asyncio.run(main_co()))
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


def test_aclose_injects_generator_exit_and_is_idempotent():
    _run_program('acceptance aclose', ACCEPTANCE, 'closing\n1\n')


def test_aclose_on_unstarted_generator_never_runs_body():
    _run_program('unstarted aclose', NEVER_STARTED, '99\n')


def test_aclose_on_field_held_generator_from_async_method():
    _run_program('field-held aclose', FIELD_HELD_ACLOSE, 'closing\n1\n')


def test_aclose_on_generator_that_yields_during_close_is_runtime_error():
    _run_program('yields during close', YIELDS_DURING_CLOSE, '41\n')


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
