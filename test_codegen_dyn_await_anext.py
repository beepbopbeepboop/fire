"""Regression: async generator VALUES and `await anext(g)` on the compiled path.

Part 2 of the contextlib `__aexit__` dynamic-await work (async generator
objects as first-class values, and `await anext(x)`). A compiled async
generator called as a value (`g = agen()`,
`self.gen = agen()`) yields a word that an async function advances with
`await anext(g)`; the consumer needs no static knowledge of the generator.

Programs 1, 2 and 3 are compiled AND run; stdout is the assertion. Program 2
(the field-held generator read by an async METHOD) was refused while an async
method's `self` was an untyped word in its coroutine unit; master now types
that receiver, so the read compiles and runs, and the test asserts the run.

Built with the same harness as test_regress_codegen_async_with_aenter_boxed.py.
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


AGEN = '''
async def agen():
    yield 1
    yield 2
'''

LOCAL_TWO_VALUES = AGEN + '''
async def use() -> Int:
    g = agen()
    a = await anext(g)
    b = await anext(g)
    return a * 10 + b

def main():
    print(asyncio.run(use()))
'''

EXHAUSTION = AGEN + '''
async def use() -> Int:
    g = agen()
    a = await anext(g)
    b = await anext(g)
    try:
        x = await anext(g)
    except StopAsyncIteration:
        return 99
    return 0

def main():
    print(asyncio.run(use()))
'''

FIELD_HELD = AGEN + '''
class AGCM:
    def __init__(self):
        self.gen = agen()

    async def first(self) -> Int:
        return await anext(self.gen)

async def main_co() -> Int:
    h = AGCM()
    return await h.first()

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


def test_local_held_generator_two_values():
    _run_program('local two values', LOCAL_TWO_VALUES, '12\n')


def test_exhaustion_is_catchable_stop_async_iteration():
    _run_program('exhaustion', EXHAUSTION, '99\n')


PARAMETERISED = '''
async def agen(n: Int):
    yield n
    yield n + 1

async def use() -> Int:
    g = agen(5)
    a = await anext(g)
    b = await anext(g)
    return a * 10 + b

def main():
    print(asyncio.run(use()))
'''


def test_positional_parameters_reach_the_generator():
    _run_program('positional parameter', PARAMETERISED, '56\n')


def test_field_held_generator_read_by_async_method():
    _run_program('field-held', FIELD_HELD, '1\n')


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
