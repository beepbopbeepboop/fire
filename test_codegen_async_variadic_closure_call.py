"""Regression: a variadic capturing async closure returned as a value
and awaited through that word (contextlib inner part8).

`async def inner(*args, **kwds)` returned from a sync factory used
to bind as a bound-method word whose trampoline expects the PACKED
(MojoList*, MojoDict*) pair, while generic dispatch
(mojo_dyn_call / mojo_fnptr_call_N) feeds user arguments
positionally — `_start` received `20` as its `MojoList *` and the
run raised `TypeError: object is not iterable`. The closure word
for a variadic unit is now a MojoVarargFn: the runtime packs the
tail and calls the trampoline `(env, fixed..., packed, k)`, which
is the convention the trampoline already had.

Shapes: module-function factory, the contextlib decorator shape
(instance `__call__`, part7 spelling, `async with` inside inner),
and fixed leading parameters before the tail.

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


MODULE_FACTORY = '''import asyncio

def make(func):
    async def inner(*args, **kwds):
        return await func(*args, **kwds)
    return inner

async def foo(a, b):
    return a + b

async def main_co():
    decorated = make(foo)
    v = await decorated(20, 22)
    print(v)

def main():
    asyncio.run(main_co())
'''

CONTEXTLIB_SHAPE = '''import asyncio

class Ctx:
    async def __aenter__(self):
        return self
    async def __aexit__(self, exc_type, exc, tb):
        return False

class Dec:
    def _recreate_cm(self):
        return Ctx()
    def __call__(self, func):
        async def inner(*args, **kwds):
            async with self._recreate_cm():
                return await func(*args, **kwds)
        return inner

async def foo(a, b):
    return a + b

async def main_co():
    d = Dec()
    decorated = d(foo)
    v = await decorated(20, 22)
    print(v)

def main():
    asyncio.run(main_co())
'''

FIXED_LEADING = '''import asyncio

def make(func):
    async def inner(a, b, *args, **kwds):
        return await func(a, b)
    return inner

async def foo(a, b):
    return a + b

async def main_co():
    decorated = make(foo)
    v = await decorated(20, 22, 99)
    print(v)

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
    r = run_captured([exe])
    check(f'{name}: runs cleanly', r.returncode == 0, f'rc={r.returncode} stderr={r.stderr[:300]}')
    check(f'{name}: stdout', r.stdout == want_stdout, f'got {r.stdout!r}, want {want_stdout!r}')


def test_variadic_closure_module_factory():
    _run_program('variadic closure via module factory', MODULE_FACTORY, '42\n')


def test_variadic_closure_contextlib_shape():
    _run_program('variadic closure contextlib shape', CONTEXTLIB_SHAPE, '42\n')


def test_variadic_closure_fixed_leading():
    _run_program('variadic closure fixed leading', FIXED_LEADING, '42\n')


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
