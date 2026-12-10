# CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part4: an async method calling a plain method on `self` passes the word-typed `self` where `<Struct> *` is expected

Part 4 of the split replan of
`bugs/hard/CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit.md`.
Parts 1–3 are landed and their docs deleted (part 1: vararg `__aexit__`
direct await; parts 2–3: the nested-`inner` frontend shape, commit
a41829c4f). This part is what that shape still lacks at the g++ stage.

## Goal

An async method may call an ordinary (sync) method on its own receiver:

```mojo
async def inner(self, f, *args, **kwds):
    async with self._recreate_cm():
        return await f(*args, **kwds)
```

## Current behaviour (measured 2026-12-10)

```python
import asyncio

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
```

CPython prints `42\n`. The compiled path gets past every refusal and
fails only at g++:

```
prog_async.cpp:582:45: error: invalid conversion from 'int64_t' to 'Deco*'
    _mg_acm_1 = (int64_t)(Deco__recreate_cm(self));
```

The async method's unit signature is
`_mojoasync_Deco_inner_impl(int64_t, ...)` — `self` is a word — while the
sync method's prototype is `Deco *Deco__recreate_cm(Deco *)`. The call
site passes the word straight through with no cast. (Callers of the
async unit cast the other way, `(int64_t)(intptr_t)(ctx)`, so the word
convention at the async boundary is deliberate and load-bearing.)

The part-3 test (`test_regress_codegen_contextlib_async_decorator_shape.py`)
does not cover this: it is frontend-compile-only (asserts `co_await` in
the emitted cpp, never builds with g++) and its `inner` is a nested
function whose `_recreate_cm` returns a fresh `Ctx()`. A full-build
probe of that nested shape (2026-12-10) is refused earlier still, at
`d(foo)` — calling a `Dec` instance through `__call__` inside an async
body — so whether the nested variant shares this receiver defect at the
g++ stage is unmeasured; this part's measurement is the async-method
variant above, which is the same receiver-word problem in its smallest
form.

## Acceptance

The program above, compiled and run, prints `42\n`.

## Done when

`python3 test_codegen_async_method_self_call.py` — new file, not
registered in `tools/suite.py`. Reuse `_build_async_program` from
`test_regress_codegen_async_with_aenter_boxed.py`; assert exact stdout.
`test_regress_codegen_contextlib_async_decorator_shape.py` must still
pass.

## Implementation notes

- `_gen_cpp_async_unit` (`mojo/backend_gimple/cpp_async.py`) emits the
  `self` parameter as `int64_t`. `_gen_cpp_generator_unit` instead seeds
  the receiver struct and types `self` as `<Struct> *`
  (`_cpp_gen_self_struct`); the async unit already knows the struct for
  field reads (`self.gen` works — see the dynamic-await tests), so the
  struct is available where the call is emitted.
- The emission site is the plain method-call lowering inside a
  coroutine body (`mojo/backend_gimple/cpp_core.py`): when the callee
  resolves to a known struct method whose prototype takes `<Struct> *`,
  cast the receiver word: `(<Struct> *)(intptr_t)self` — the same idiom
  `_cps_return_tail`'s async arm uses to cast `self` back at `co_return`
  (a41829c4f), and `_cpx_member_expr` uses for self-field reads.
- Do not change the async unit's word-typed `self` signature: every
  protocol call site (async-with, awaiter construction) already passes
  `(int64_t)(intptr_t)(...)` and would need changing in lockstep.
- Check the same cast is needed (or already present) for a method call
  on a struct-typed local inside a coroutine body, e.g.
  `d._recreate_cm()` where `d` is a local — if that path already casts,
  reuse its predicate rather than adding a second one.

## Out of scope

- Vararg `__aexit__` through the async-with protocol (part 5).
- Exception-typed arguments to async methods (part 6).
- Calling an instance through `__call__` inside a coroutine body
  (the `d(foo)` refusal above; file separately if it survives).

## Status (2026-12-10)

Filed from measurement. Not started.
