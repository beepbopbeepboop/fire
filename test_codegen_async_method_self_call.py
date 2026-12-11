"""Regression: an async METHOD calling a plain method on `self`
compiles and runs on the cpp coroutine backend.

An async method's unit signature carries `self` as an `int64_t` word
(the convention every protocol call site passes), while a plain struct
method's prototype takes `<Struct> *`. The self-call sites emitted the
bare word, which g++ rejects (`invalid conversion from 'int64_t' to
'Deco*'`); they now emit the same `(Struct *)(intptr_t)(self)` cast the
self-field read already used. Generator methods, whose `self` is a real
`<Struct> *` parameter, are unchanged.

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


SELF_METHOD_CALL = '''import asyncio

async def cb(a, b):
    return a + b

class Deco:
    def _recreate_cm(self):
        return self
    async def __aenter__(self):
        return self
    async def __aexit__(self, typ, value, traceback):
        return False
    async def inner(self, f, *args, **kwds):
        async with self._recreate_cm():
            return await f(*args, **kwds)

async def main_co():
    d = Deco()
    v = await d.inner(cb, 20, 22)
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


def test_async_method_calls_plain_method_on_self():
    _run_program('self method call', SELF_METHOD_CALL, '42\n')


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
