# CODEGEN_contextlib_aexit_dynamic_await_on_async_generator-part1: dynamic `await` of a stored coroutine handle

Part 1 of 6 of the split replan of
`bugs/hard/CODEGEN_contextlib_aexit_dynamic_await_on_async_generator.md`.
Filed under `bugs/` (EASY class) by policy; the original stays a hard doc and
only carries the `SPLIT:` line.

## Goal

Make `await <value>` work when `<value>` is a compiled async coroutine handle
(the opaque handle is stored as one `int64_t` word) that was produced earlier
and is now held somewhere the await site cannot see the producing call:

- a local — `c = inner()` then `await c`;
- a class/struct field — `self.c = inner()` then `await self.c`.

This is the type-erased half of the parent bug. `await inner()` (a call
target) already works; `await c` (a value target) does not. Nothing about
async generators is involved in this part.

## Current behaviour (measured 2026-12-08)

```python
async def inner() -> Int:
    return 5

async def outer() -> Int:
    c = inner()
    v = await c
    return v
```

`gimple_codegen.compile_to_gimple_with_cpp` refuses the whole module with:

```
Unsupported shape(s): outer: only `await asyncio.sleep(<seconds>)` (as a bare
statement), `await asyncio.sock_recv(<fd>)`, or `await <call to another
compiled async function this module already compiled>` is supported in a
compiled async function body (got IdentExpr).
```

The field shape (`self.c = inner()` in `__init__`, `await self.c` in a method)
is refused by the same whole-module gate but with **no** `Unsupported shape(s)`
detail at all — trace which check refuses it before `_cpx_await_expr` does.
By contrast `v = await inner()` and `async for` over a generator both compile
today, so producing a handle as a value and consuming a *statically named*
callee are already supported.

## Acceptance

Two programs, each compiled **and run**; stdout is the only assertion:

1. Local-held handle

   ```mojo
   import asyncio

   async def inner() -> Int:
       await asyncio.sleep(0)
       return 7

   async def outer() -> Int:
       c = inner()
       return await c

   def main():
       print(asyncio.run(outer()))
   ```

   prints `7\n`.

2. Field-held handle

   ```mojo
   import asyncio

   async def inner() -> Int:
       await asyncio.sleep(0)
       return 9

   class Holder:
       def __init__(self):
           self.c = inner()
       async def get(self) -> Int:
           return await self.c

   async def main_co() -> Int:
       var h = Holder()
       return await h.get()

   def main():
       print(asyncio.run(main_co()))
   ```

   prints `9\n`.

The `await asyncio.sleep(0)` inside `inner` is deliberate: the handle is
suspended and resumed through the scheduler, so a lowering that merely returns
a cached value or runs the body eagerly does not pass.

## Done when

`python3 test_codegen_dyn_await_handle.py`

New file `test_codegen_dyn_await_handle.py` (do **not** register it in
`tools/suite.py`): it compiles both programs with
`gimple_codegen.compile_to_gimple_with_cpp`, builds them with the tree's real
link pipeline, runs them, and asserts `rc == 0` plus the exact stdout above.
Reuse `_build_async_program` from `test_regress_codegen_async_with_aenter_boxed.py`
(gcc `-fgimple`, g++ `-std=c++20`, `runtime/fire_runtime.c` +
`runtime/fire_async_runtime.cpp`); do not write a second compiler harness.
Expected cost is the same as that file's existing cases: about 4 s, well under
1 GB.

## Implementation notes

- `_cpx_await_expr` (`mojo/backend_gimple/cpp_core.py`, ~7040-7306) is the
  single await lowering. Today it accepts `asyncio.sleep`, `asyncio.sock_recv`,
  and `await <call>` resolved through `_async_api` / `_async_gen_api` /
  `_async_closure_api` / callable-param maps; everything else reaches the final
  `_UnsupportedAsyncShape`. Add one branch that recognises a **non-call
  target** and emits a `co_await` on a new type-erased awaiter.
- Measured shape of the stored value: a handle held in a local or field is an
  `int64_t` **word**, not a `MojoAsync *`. `c = inner()` emits `int64_t c; c =
  _mj_w(inner());` (the handle is cast to `void *` then to `int64_t`), and
  `self.c = inner()` stores the same word in an inferred `int64_t` field. So
  the new branch cannot key on a `MojoAsync *` ctype; it must cast the word
  back (`(MojoAsync *)(intptr_t)word`) when constructing the awaiter. This is
  also why the original doc's `mojo_dyn_await(handle_word)` sketch fits: the
  dynamic-await primitive takes the word.
- Consequence to decide deliberately: a bare `await <ident>` is already let
  through `_async_quick_eligible` (`mojo/middle/exprtypes.py` ~482), and a
  word no longer carries provenance. Prefer recording "this local/field was
  assigned from a compiled async call" when the codegen already has that fact
  (the value-consumed `{base}_start` path in `emit_calls.py` ~6325) and use it
  to keep `await <ordinary int local>` refused; if that provenance is not
  available cheaply, document the widening instead of pretending the word is
  type-safe.
- The existing `{base}_Awaiter` composition works because the callee's promise
  type is known at the call site. A stored handle has no such type, so the
  "wake the awaiting coroutine when this handle finishes" link must live
  outside the promise. Two viable shapes; pick ONE and use it for parts 2-4 as
  well:
  (a) a scheduler-side continuation map keyed by handle address in
  `runtime/fire_async_runtime.cpp` (same shape as the existing
  `mojo_async_register_read` per-fd map), or
  (b) a per-handle record, registered when the handle is created, carrying a
  `set_continuation` thunk next to the resume/destroy functions.
- The awaiter must `mojo_async_schedule_ready(handle)` and suspend; the top
  level `asyncio.run` already drains the ready queue via
  `mojo_async_run_until_complete`, so no new driver is needed.
- Keep an honest refusal for `await None` and for literal targets. An ordinary
  integer local is not statically distinguishable from a handle (both are
  `int64_t` words), so use the provenance noted above if it is available;
  otherwise state the widening explicitly instead of claiming a type check the
  codegen does not perform.

## Out of scope

- Parameters that receive a handle (`async def use(c): await c`). The parent
  bug needs locals and fields; an unannotated parameter needs its own C-type
  inference work and is a later widening, not this part.
- Async generators and `anext` / `aclose` / `athrow` (parts 2-4).
- `await` inside `finally` (part 5).
