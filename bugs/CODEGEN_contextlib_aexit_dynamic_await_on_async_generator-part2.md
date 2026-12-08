# CODEGEN_contextlib_aexit_dynamic_await_on_async_generator-part2: async generator objects as first-class values, and `await anext(x)`

Part 2 of 6 of the split replan of
`bugs/hard/CODEGEN_contextlib_aexit_dynamic_await_on_async_generator.md`.
Depends on part 1 (the type-erased dynamic await).

## Goal

Make a compiled async generator a first-class runtime value and let an async
function advance it with

```python
g = agen()
v = await anext(g)
```

including exhaustion: the third `anext` raises a **catchable**
`StopAsyncIteration`, not a silent zero and not a hard abort. The generator may
be held in a local or in a struct/class field (`self.gen`); the consuming
function must not need the generator's static identity.

## Current behaviour (measured 2026-12-08)

```python
async def agen():
    yield 1
    yield 2

async def use() -> Int:
    g = agen()
    a = await anext(g)
    return a
```

is refused with:

```
Unsupported shape(s): use: 'agen(...)': the consumed generator is not
registered yet in this pass (it is defined later in the module, or it is not
a generator this codegen supports).
```

`g = agen()` alone is refused identically **inside an async function body**.
From an ordinary function (measured with `class AGCM: def __init__(self):
self.gen = agen()`), the call is not connected at all: it lowers to the plain
C weak stub

```
agen: unavailable in compiled mode
```

whose body prints that string and returns `0`. So `self.gen` silently holds a
null handle today — a worse failure than refusal, and another reason the value
path needs a real `{base}_start` rather than call-site special-casing.
`await anext(g)` / `await self.gen.anext()` on a non-generator stub reach the
general `_UnsupportedAsyncShape` with `(got CallExpr)`. `async for` over a
direct call works today and must keep working.

## Acceptance

Three programs, each compiled **and run**:

1. local, two values: `agen()` yields 1 then 2, then

   ```mojo
   g = agen()
   a = await anext(g)
   b = await anext(g)
   return a * 10 + b
   ```

   prints `12\n`.

2. field-held: `self.gen = agen()` in `__init__`, then a method

   ```mojo
   async def first(self) -> Int:
       return await anext(self.gen)
   ```

   prints `1\n`.

3. exhaustion: after consuming 1 and 2,

   ```mojo
   try:
       x = await anext(g)
   except StopAsyncIteration:
       return 99
   return 0
   ```

   prints `99\n`.

## Done when

`python3 test_codegen_dyn_await_anext.py`

New file `test_codegen_dyn_await_anext.py` (do **not** register it in
`tools/suite.py`): compile/build/run each program and assert exact stdout as
above. Reuse `_build_async_program` from
`test_regress_codegen_async_with_aenter_boxed.py`; do not add a second
compiler harness. Expected cost about 4-6 s, under 1 GB.

## Implementation notes

- `_gen_cpp_async_generator_unit` (`mojo/backend_gimple/cpp_async.py`,
  ~4026-4308) already emits, per generator type: the promise, its typed
  `handle`, `{base}_impl(args)`, and `{base}_AnextAwaiter` whose `await_resume`
  returns `!h.done()` and rethrows a staged `_MojoCppExc`. What is missing is
  any way to name and drive a generator **value**, and any `extern "C"` entry
  point for it.
- `_cpp_async_for_stmt` (`mojo/backend_gimple/cpp_core.py`, ~12950) is the only
  consumer; it constructs `{base}_impl(args).h` inline. Do not break it.
- Mirror the existing per-generator runtime registry used by the plain
  generator path (`mojo_gen_sig_register`, emitted around
  `cpp_async.py` ~1842-1922) with an async-generator record: at minimum
  `next(void *)`, `close(void *)`, `athrow(void *, _MojoCppExc)` and
  `destroy(void *)` thunks, plus the `{base}_impl` constructor. Register the
  record when `{base}_start(...)` produces a handle; `{base}_start` must return
  the opaque handle as a value so `g = agen()` can store it.
- If part 1 chose the scheduler-side continuation map, `next` only has to
  stage the generator and schedule it; otherwise the thunk sets the awaiting
  coroutine as the promise's continuation. Either way `await anext(g)` must
  suspend the consumer, not spin.
- On exhaustion raise `_MojoCppExc{_exc_type_id('StopAsyncIteration'), ...}`
  (`_exc_type_id` is `mojo/backend_gimple/emit_infra.py:107`) so the existing
  `try/except` dispatch in `_cpp_try_stmt` (`cpp_core.py` ~13369) catches it.
  Reuse the promise's `exc` / `exc_pending` channel for a generator-thrown
  exception; do not invent a second error path.
- `anext` is a builtin name (`anext(x)`), not a method; recognise it in `_cpp_expr`
  before generic call lowering.

## Out of scope

- `aclose` (part 3) and `athrow` (part 4): this part's record may declare the
  slots, but only `next` needs to work here.
- `async for` syntax changes; the existing static path stays as it is.
- Passing an async generator through a function parameter or `*args` (the
  parent bug's `func(*args, **kwds)` is the separately claimed
  `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md`).
