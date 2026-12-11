"""Regression (contextlib exit-wrapper part5-part2): a call through a
callable-valued LOCAL in a compiled coroutine body, in its three spellings —
plain sync call, awaited call, and `*`-splat call.

Lib/contextlib.py's AsyncExitStack.__aexit__ binds `is_sync, cb =
self._exit_callbacks.pop()` and then does `cb(*exc_details)` /
`await cb(*exc_details)`; enter_async_context binds `_enter = cls.__aenter__`
and does `await _enter(cm)`. A callable held in a PARAMETER already lowers
(through the `_cpp_dyn_call_expr` packing), and so does its `*`/`**` form;
a callable held in a LOCAL still refuses:

    a call to unresolved callee 'f(...)' is not supported in a compiled
    generator/coroutine body (... or a declared callable-value local)

and the awaited form refuses with the honest "only `await asyncio.sleep...`"
message. Compile-only: each source must compile on the cpp backend and emit
a co_await.

Run:  python3 test_regress_codegen_contextlib_part5_p2_callable_local_call.py
"""
import os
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
