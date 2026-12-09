# CODEGEN: the contextlib `_exit_wrapper` shape — awaiting a CAPTURED callable, end to end (part 3 of 3)

Split out of `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md`
(SPLIT). Part 3 of 3 — the original doc's headline shape. Builds on parts 1
and 2.

## Goal

Make `Lib/contextlib.py`'s `AsyncExitStack._create_async_cb_wrapper` shape
compile and run on the C++20-coroutine path:

```python
def _create_async_cb_wrapper(callback, /, *args, **kwds):
    async def _exit_wrapper(exc_type, exc, tb):
        await callback(*args, **kwds)
    return _exit_wrapper
```

i.e. an `async def` nested inside a (static) method that AWAITS A CAPTURED
callable — `callback` is a free variable of the enclosing method, threaded
into the nested unit as a trailing capture parameter, and the body calls it
through a captured `*args` / `**kwds`. After parts 1 and 2 this is the last
gap: the nested unit must see the captured callable through part 2's
dyn-call gate, and the whole shape must build, link and run with output
matching CPython.

## Measured state (2026-12-08, this tree)

The original doc's Status (2026-12-07) guessed the gap was nested-async
DISCOVERY ("the discovery loop may not process `_exit_wrapper` because it's
nested inside a static method of a StructDef"). THAT GUESS IS STALE — measured
false on this tree:

- Discovery and compilation of a nested `async def` inside a struct method
  WORK: a nested def awaiting a KNOWN compiled async callee compiles (unit
  `_mojoasync_CbWrap_make__exit_wrapper_*` emitted, full `_start` /
  `_is_done` / `_value` / `_destroy` / `_translate_pending_exc` extern set),
  and a nested def capturing a plain int compiles (the capture arrives as a
  trailing `int64_t value` parameter). Both under `MOJO_CORO=cpp` AND under
  the default stackswitch backend.
- The `*args` / `**kwds` capture-name normalization in
  `_compute_nested_closure_captures` (cpp_async.py:2617-2630, landed 0a67ef22e)
  is present, so the captured `args` / `kwds` thread through (the asterisked
  outer_scope keys resolve to the bare names the closure reads).
- What REFUSES today (the real gap): the nested def awaiting the CAPTURED
  callable — `await callback(*args, **kwds)` — hits part 2's refusal, because
  the captured `callback` is not yet visible through part 2's dyn-call gate
  inside the nested unit, and (per the original doc) the nested unit's
  capture-parameter wiring is the missing link.

So the remaining work is capture VISIBILITY through the gate + proving the
shape end to end — NOT discovery, and NOT a new await mechanism (part 2's
generic awaiter + `_cpp_dyn_call_expr` packing are the mechanism).

## Scope

- Make the threaded capture that holds a callable visible to part 2's
  dyn-call gate inside the nested unit: the capture parameter (`callback`)
  must be declared word-or-cstr in `gen._cpp_declared` and listed in
  `gen._cpp_param_names` (or `_cpp_word_locals`) for the unit body, so
  `_cpp_dyn_call_expr`'s gate admits `callback(*args, **kwds)` and part 2's
  routing lowers the await.
- The capture sites: the struct-method closure pass (module_gen.py:22410-22451)
  and the top-level-function closure pass (module_gen.py:22363-22408), plus
  `_gen_cpp_async_unit`'s `extra_captures` threading (cpp_async.py) — verify
  the capture's ctype is a WORD (the callable travels as the `_start` address
  word after part 1), not a boxed/typed value.
- The nested unit's `_start` entry must be reachable as a value for the
  DRIVER (`w = create_cb_wrapper(...); await w(...)`) — part 1's redirect set
  must cover the nested/closure units (`_nested_async_api` /
  `_async_closure_api`); if part 1 only covered top-level `_async_api`,
  extend it here.
- `await w(...)` (word-local callee in the driver) is part 2's routing; if
  part 2 left a gap for word locals holding a NESTED unit's `_start`, close
  it here.

## Acceptance

- The original doc's headline shape compiles under `MOJO_CORO=cpp`: a nested
  `async def` inside a (static) method awaiting a captured callable with
  `*args` / `**kwds`, where the callable is a compiled async function passed
  as a value.
- It RUNS: the captured callback executes with the captured arguments, the
  program's stdout matches CPython's, exit 0.
- The captured `*args` / `**kwds` reach the callback faithfully (the callback
  receives the captured elements/entries, in order).
- An exception raised inside the captured callback propagates out through the
  awaited `_exit_wrapper` (part 2's awaiter rethrow), matching CPython.
- A shape the gate still cannot resolve keeps the honest refusal (no silent
  miscompile); the existing whole-module "unhandled async function(s)" net
  still fires for genuinely unsupported shapes.

## Out of scope

- The await MECHANISM itself (part 2) and async-functions-as-values (part 1)
  — reuse, do not re-implement.
- The rest of `Lib/contextlib.py` compiling: the sibling docs own the other
  contextlib blockers (`__aexit__` dynamic await on an async generator;
  `async with` requiring compiled `__aenter__`/`__aexit__`). This part is the
  `_exit_wrapper` / captured-callback shape only — do NOT try to make the
  whole stdlib module compile here.
- The stack-switch (A3) backend's own lowering (the cpp path is this doc's
  frame).

## Done when

`python3 test_await_captured_callable.py` passes. New file
`test_await_captured_callable.py` (repo root): pins `MOJO_CORO=cpp`,
builds+runs a faithful reduction of the shape (harness mirrors / imports
`test_gimple_async_runner.py`'s `_build_async_program`), asserting stdout
against CPython. Candidate program (measured to refuse today at exactly the
await; the worker may adjust the driver within the part's scope):

```python
import asyncio

async def on_exit(tag, n):
    print(tag, n)

struct CbWrap:
    @staticmethod
    def create_cb_wrapper(callback, /, *args, **kwds):
        async def _exit_wrapper(exc_type, exc, tb):
            await callback(*args, **kwds)
        return _exit_wrapper

async def run_one():
    w = CbWrap.create_cb_wrapper(on_exit, "exited", 7)
    await w(None, None, None)

def main():
    asyncio.run(run_one())
```

CPython prints `exited 7`; the compiled program must too. (An alternative
driver — awaiting the nested def BY NAME from the enclosing async method,
`await _exit_wrapper(None, None, None)` — is acceptable if the returned-word
driver drags in unrelated machinery; the part's scope is the captured-callback
await, not the driver's call convention.) Cheap: small module + async runtime
link, same tier as `gimple-async-runner`. [Registering the file in
tools/suite.py is a follow-up, not part of this part.]

## Dependencies

Requires parts 1 AND 2, both LANDED (part 1: the async-function-as-value
redirect in `_funcptr_target` / `calls_shared._callable_value_symbol`,
pinned by `test_async_fn_as_value.py`; part 2: the dyn-call routing and
the generic awaiter for `await <call through a callable word>`, pinned by
`test_await_callable_param.py`): the value redirect (part 1) and the
dyn-call routing + generic awaiter (part 2) are the mechanism this part
points at the captured shape.
Land part 3 last.
