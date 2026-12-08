"""Regression: async generator VALUES and `await anext(g)` on the compiled path.

Part 2 of the split of bugs/hard/CODEGEN_contextlib_aexit_dynamic_await_on_
async_generator.md. A compiled async generator called as a value (`g = agen()`,
`self.gen = agen()`) yields a word that an async function advances with
`await anext(g)`; the consumer needs no static knowledge of the generator.

Programs 1 and 3 are compiled AND run; stdout is the assertion. Program 2 (the
field-held generator read by an async METHOD) is not reachable yet: an async
method's `self` is an untyped word in its coroutine unit, so the read is
refused honestly. The test pins that refusal so the gap cannot turn into a
silent miscompile, and it flips to a run check once the method unit is typed.

Built with the same harness as test_regress_codegen_async_with_aenter_boxed.py.
"""
import os
import subprocess
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

import gimple_codegen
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
    r = subprocess.run([exe], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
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


def test_field_held_generator_is_refused_not_miscompiled():
    # Until async methods carry a typed `self`, the module must not compile
    # (a compiled `mojo_getattr_any` on the erased receiver would raise at run
    # time). The refusal names the reason.
    try:
        gimple_codegen.compile_to_gimple_with_cpp(_prefix(FIELD_HELD), filename='prog.mojo')
    except Exception as e:
        msg = str(e)
        check('field-held: refused with the typed-receiver reason',
              'statically typed receiver' in msg, msg[:300])
        return
    check('field-held: refused with the typed-receiver reason', False,
          'the module compiled; it must be refused until the async method unit is typed')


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
