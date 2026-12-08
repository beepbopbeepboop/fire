# CODEGEN_contextlib_aexit_dynamic_await_on_async_generator-part3: `await x.aclose()` on an async generator

Part 3 of 6 of the split replan of
`bugs/hard/CODEGEN_contextlib_aexit_dynamic_await_on_async_generator.md`.
Depends on part 2 (the generator value and its runtime record).

## Goal

`await x.aclose()` — where `x` is a compiled async generator held in a local or
a field — compiles, runs, throws `GeneratorExit` at the generator's current
suspension point, lets the generator's `except GeneratorExit` / `finally`
cleanup run, and completes normally. On an already closed or exhausted
generator, `aclose()` is a no-op.

## Current behaviour (measured 2026-12-08)

```python
async def agen():
    yield 1

class Ctx:
    def __init__(self):
        self.gen = agen()
    async def done(self):
        await self.gen.aclose()
```

is refused with:

```
Unsupported shape(s): done: only `await asyncio.sleep(<seconds>)` (as a bare
statement), `await asyncio.sock_recv(<fd>)`, or `await <call to another
compiled async function this module already compiled>` is supported in a
compiled async function body (got CallExpr).
```

(With a real generator, the field assignment `self.gen = agen()` from an
ordinary `__init__` currently lowers to the weak stub
`agen: unavailable in compiled mode` and stores a null handle — part 2 replaces
that with a real value; the `aclose` await itself is this part's subject.)

## Acceptance

One program, compiled **and run**:

```mojo
import asyncio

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
```

prints exactly `closing\n1\n`:

- `closing` proves `aclose` injected `GeneratorExit` at the `yield` (destroying
  the frame silently is not enough);
- the second `aclose` prints nothing (idempotent no-op);
- `1` proves the first value survived and the coroutine resumed correctly.

## Done when

`python3 test_codegen_dyn_await_aclose.py`

New file `test_codegen_dyn_await_aclose.py` (do **not** register it in
`tools/suite.py`): compile/build/run the program with the
`_build_async_program` harness from
`test_regress_codegen_async_with_aenter_boxed.py` and assert exact stdout
`closing\n1\n` (plus `rc == 0`). Expected cost about 3-4 s, under 1 GB.

## Implementation notes

- The `close(void *)` thunk from part 2 must:
  1. if the handle is already done, return;
  2. otherwise stage `_MojoCppExc{_exc_type_id('GeneratorExit'), ...}` into the
     promise's `exc` / `exc_pending` fields (the same channel
     `_AnextAwaiter::await_resume` already reads, `cpp_async.py` ~4291-4306)
     and schedule/resume the generator;
  3. treat normal completion and a propagated `GeneratorExit` as success;
  4. treat a generator that yields during close as an error (real Python
     raises `RuntimeError`); do not silently swallow it.
- Do not implement `aclose` as `h.destroy()` alone. Frame destruction runs the
  RAII `finally` guards, but it never runs `except GeneratorExit` bodies, and
  the parent bug's `__aexit__` relies on real close semantics.
- `<base>_start`/the record needs the promise's dynamic type, so the
  close/next/athrow thunks are emitted next to `{base}_impl` in the same
  translation unit, exactly like the existing `{base}_AnextAwaiter`; the
  callback the consumer holds is a plain function pointer.
- If `x` is statically a known generator (local assigned directly from
  `agen()`), it is acceptable for the lowering to use the typed path, but the
  field case must go through the record — one implementation of close
  semantics, not two.

## Out of scope

- `athrow` (part 4).
- Closing a plain (non-async) generator (`g.close()` already exists on the
  plain-generator path) — leave that path alone.
- Running `aclose()` from a `finally:` block; that lowering is part 5.
