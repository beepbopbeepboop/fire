"""Regression: container methods on a LIST-typed receiver that is not a bare
local, inside a compiled coroutine body.

`<struct>.list_field.pop()` / `.append(v)` / `.extend([...])` and the
tuple-unpack of a `pop()` result used to:

  - emit C++ member-call syntax on a `MojoList *`
    (`((S *)(intptr_t)(s))->cbs.pop()`), which g++ rejects outright
    ("request for member 'pop' in ..., which is of pointer type
    'MojoList*'"); and
  - classify `a, b = self.cbs.pop()` as an UNRESOLVED CALL, which emits the
    call for side effects and then binds every target to a literal 0 — a
    silently wrong body, not just a refusal; and
  - refuse a `*`-splat call through a callable unpacked from that row
    ("a `*`/`**`-unpack call argument is not supported"), because the
    unpacked words carried no "unknown-kind object" provenance.

CPython's Lib/contextlib.py `AsyncExitStack.__aexit__` needs all three:
`is_sync, cb = self._exit_callbacks.pop()`, then `cb(*exc_details)` /
`await cb(*exc_details)`.

Two checks:

  - COMPILE: a METHOD coroutine (`self.<field>`) compiles and emits the
    runtime helpers, not `-><field>.pop()`.
  - RUN: one executable is built and compared with CPython for the whole
    chain — append/extend on a field list, two pops, their tuple-unpack
    (one row of ints, one holding a callable), a `*`-splat call through the
    unpacked callable, its await, and `len()` of the field list afterwards.

Run:  python3 test_regress_coroutine_field_list_pop.py
"""
import os
import subprocess
import sys

os.environ.setdefault('MOJO_CORO', 'cpp')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

# `self.<field>` receiver: the MemberExpr-receiver arm of the container-method
# lowering. Before the fix this emitted `->cbs.pop()` and `->cbs.extend(...)`.
SELF_SRC = r'''async def tick():
    pass

class S:
    def __init__(self):
        self.cbs = []

    async def run(self, v):
        await tick()
        self.cbs.append(v)
        a, b = self.cbs.pop()
        self.cbs.extend([a, b])
        return 0

def main():
    pass
'''

# The whole chain, end to end. `s` is a struct-typed parameter, so every
# receiver below is a field read whose `MojoList *` type comes from the
# struct's own layout, not from a local's binding.
RUN_SRC = r'''import asyncio

async def add3(a, b, c):
    return a + b + c

async def tick():
    pass

class S:
    def __init__(self):
        self.cbs = []
        self.parts = []

async def run(s, args):
    await tick()
    s.parts.extend([1, 2, 3])
    a, b = s.cbs.pop()
    s.parts.append(a)
    s.parts.append(b)
    is_sync, cb = s.cbs.pop()
    r = cb(*args)
    h = await r
    print(a)
    print(b)
    print(h)
    print(len(s.parts))
    return 0

def main():
    s = S()
    w = add3
    s.cbs.append([1, w])
    s.cbs.append([7, 8])
    asyncio.run(run(s, [1, 2, 3]))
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


def test_self_field_list_methods_compile():
    """`self.<list>.<method>` in a method coroutine lowers through the
    runtime helpers instead of invalid C++ member-call syntax."""
    name = 'container methods on a self field compile'
    try:
        _c, cpp = gimple_codegen.compile_to_gimple_with_cpp(
            SELF_SRC, filename='field_list_methods.mojo')
    except Exception as e:
        check(name, False, f'exception: {e}')
        return
    bad = [ln.strip() for ln in (cpp or '').splitlines()
           if '.pop()' in ln and '->' in ln]
    check(name,
          bool(cpp) and 'co_await' in cpp
          and 'mojo_list_pop(' in cpp and 'mojo_list_append_int(' in cpp
          and not bad,
          f'cpp_len={len(cpp or "")} bad={bad[:2]}')


def test_field_list_methods_run():
    """Build and RUN the chain and compare with CPython: the unpacked slots
    must be the row's REAL values (not the literal 0 the unresolved-call arm
    used to bind), and the callable must dispatch through `mojo_dyn_call`."""
    from test_gimple_async_runner import _build_async_program
    from exec_budget import RUN_TIMEOUT_S
    name = 'field list methods and their tuple-unpack run (stdout equals CPython)'
    try:
        # The compiled path treats a top-level `def main()` as the program
        # ENTRYPOINT, so RUN_SRC does not call it; CPython needs the call.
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
