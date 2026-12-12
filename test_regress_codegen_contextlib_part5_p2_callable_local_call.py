"""Regression (contextlib exit-wrapper part5-part2): a call through a
callable-valued LOCAL in a compiled coroutine body, in its three spellings —
plain sync call, awaited call, and `*`-splat call.

Lib/contextlib.py's AsyncExitStack.__aexit__ binds `is_sync, cb =
self._exit_callbacks.pop()` and then does `cb(*exc_details)` /
`await cb(*exc_details)`; enter_async_context binds `_enter = cls.__aenter__`
and does `await _enter(cm)`. A callable held in a PARAMETER already lowered
(through the `_cpp_dyn_call_expr` packing), and so does its `*`/`**` form;
a callable held in a LOCAL used to refuse:

    a call to unresolved callee 'f(...)' is not supported in a compiled
    generator/coroutine body (... or a declared callable-value local)

and the awaited form refused with the honest "only `await asyncio.sleep...`"
message. A local bound from a read whose kind is only known at run time
(`f = cbs.pop()`, `f = d.get(k)`, `f = arr[i]`, `f = cls.__aenter__`) holds an
object WORD of unknown kind, exactly like a callable-valued parameter's, so the
call is a dynamic call (`cpp_core._cpp_callee_is_dynamic_word` /
`_cpp_reads_unknown_kind_object`) — and a word the emitter knows to be a NUMBER
(`n = 1; n(x)`) keeps its honest refusal.

The compile checks are the acceptance shapes. The last check builds and RUNS
one real executable (gcc -fgimple + g++ -std=c++20 + the two runtimes, through
`test_gimple_async_runner._build_async_program`) and compares its stdout with
CPython's on the same source: compiling is not enough, because the value the
local is bound to has to be the real list pop, not a stub.

Run:  python3 test_regress_codegen_contextlib_part5_p2_callable_local_call.py
"""
import os
import subprocess
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

SYNC_SRC = r'''async def tick():
    pass

async def run_sync(cbs, x):
    f = cbs.pop()
    r = f(x)
    await tick()
    return r

def main():
    pass
'''

AWAIT_SRC = r'''async def tick():
    pass

async def run_await(cbs, x):
    f = cbs.pop()
    r = await f(x)
    return r

def main():
    pass
'''

SPLAT_SRC = r'''async def tick():
    pass

async def run_splat(cbs, args):
    f = cbs.pop()
    r = f(*args)
    await tick()
    return r

def main():
    pass
'''

# One program, all three spellings, each through a local bound from the list
# pop the real code uses: 6*7 + 6*7 + (1+2+3) = 90.
RUN_SRC = '''import asyncio

async def mul(a, b):
    return a * b

async def add3(a, b, c):
    return a + b + c

async def run_all(cbs_sync, cbs_await, cbs_splat, a, b, args):
    f = cbs_sync.pop()
    h = f(a, b)
    p = await h
    g = cbs_await.pop()
    q = await g(a, b)
    e = cbs_splat.pop()
    h2 = e(*args)
    s = await h2
    return p + q + s

def main():
    w = mul
    v = add3
    print(asyncio.run(run_all([w], [w], [v], 6, 7, [1, 2, 3])))
'''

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


def _compiles(name, src, refused_text, filename):
    try:
        c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
            src, filename=filename)
    except Exception as e:
        check(name, False, f'exception: {e}')
        return
    check(name,
          bool(cpp_code) and 'co_await' in cpp_code and
          refused_text not in cpp_code,
          f'cpp_len={len(cpp_code or "")}')


def test_sync_call_through_a_local_compiles():
    _compiles('sync call through a callable local compiles', SYNC_SRC,
              'unresolved callee', 'callable_local_sync.mojo')


def test_await_through_a_local_compiles():
    _compiles('await through a callable local compiles', AWAIT_SRC,
              'await asyncio.sleep', 'callable_local_await.mojo')


def test_splat_call_through_a_local_compiles():
    _compiles('splat call through a callable local compiles', SPLAT_SRC,
              'unpack call argument', 'callable_local_splat.mojo')


def test_all_three_spellings_run():
    """Build and RUN the three spellings through the real list pop and compare
    with CPython: the local must hold the callable the pop returned, and the
    call must dispatch through `mojo_dyn_call`."""
    from test_gimple_async_runner import _build_async_program
    from exec_budget import RUN_TIMEOUT_S
    name = 'all three spellings run (stdout equals CPython)'
    try:
        # The compiled path treats a top-level `def main()` as the program
        # ENTRYPOINT, so `RUN_SRC` does not call it; CPython needs the call.
        want = subprocess.run([sys.executable, '-c', RUN_SRC + '\nmain()\n'],
                              capture_output=True, text=True,
                              timeout=RUN_TIMEOUT_S)
        if want.returncode != 0:
            check(name, False, f'CPython rejected the case: {want.stderr}')
            return
        exe = _build_async_program(RUN_SRC)
        got = subprocess.run([exe], capture_output=True, timeout=RUN_TIMEOUT_S)
        out = got.stdout.decode()
        check(name, out == want.stdout,
              f'expected {want.stdout!r}, got {out!r} '
              f'(rc={got.returncode}, stderr={got.stderr[:300]!r})')
    except Exception as e:
        check(name, False, f'{e}')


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
