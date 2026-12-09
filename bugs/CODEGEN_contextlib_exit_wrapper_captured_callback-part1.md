# CODEGEN_contextlib_exit_wrapper_captured_callback-part1: constructing an imported stdlib class inside a compiled coroutine body

Part 1 of the replan of `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md`.
The original doc's `_exit_wrapper` shape (a sync factory returning a nested
`async def` that awaits a captured callable) is already landed (commits
c72e611cf, 307bacb04, 34c22b86f; `test_async_fn_as_value.py`,
`test_await_callable_param.py`, `test_await_captured_callable.py` all pass).
This part is what remains between that shape and the real
`contextlib.AsyncExitStack` code path.

## Goal

A compiled coroutine body may construct a class imported from another module
(`AsyncExitStack()` with `from contextlib import AsyncExitStack`) instead of
refusing it as an unresolved callee.

## Current behaviour (measured 2026-12-09)

```python
import asyncio
from contextlib import AsyncExitStack

async def on_exit(tag, code):
    print("exited", tag, code)

async def run_one():
    async with AsyncExitStack() as stack:
        stack.push_async_callback(on_exit, "x", 7)
        print("body")

def main():
    asyncio.run(run_one())
```

`MOJO_CORO=cpp` refuses the whole module, falling back to source:

```
run_one: a call to unresolved callee 'AsyncExitStack(...)' is not supported
in a compiled generator/coroutine body (...)
```

The refusal is raised at `mojo/backend_gimple/cpp_core.py` (~line 6930, the
end of the callee resolution in the coroutine-body call lowering). Its own
comment names this exact gap: a foreign-module struct constructor
(`Pair(name, value)`) "isn't in THIS module's struct_field_types and the ctor
branch above can't fire".

## Root cause

The coroutine-body ctor branch resolves a constructor only through the
current module's `struct_field_types`. A class defined in an imported module
(here `contextlib.AsyncExitStack`, a plain Python class whose base
`_BaseExitStack` is also foreign) is not in that table, so the call falls
through to the refusal.

## Acceptance

- The test below passes: the program prints `body` then `exited x 7`, the same
  as CPython.
- No new refusal is introduced for the same-module struct constructor case.

## Next step

1. Find where the ctor branch consults `struct_field_types` for the current
   module (grep `_cpp_exc_ctor_value` and the ctor branch just above the
   refusal in `cpp_core.py`).
2. Make the lookup also consult the imported module's class table (the same
   mechanism that resolves a cross-module call to a known imported function),
   so a foreign class's constructor is recognised as a constructor, not a
   bare C identifier.
3. Re-run the test. If the next refusal names a method of `AsyncExitStack`
   (`push_async_callback`, `__aenter__`/`__aexit__`), that is a separate
   shape: file it as the next part rather than widening this one.

## Done when

Quick test (cheap: 0.0 GB, a few seconds, one program through the async harness):

```
python3 test_await_imported_class_ctor.py
```

It exits 0 with `1 passed, 0 failed` when fixed. It is currently red, which is
the reproduction; it is not registered in `tools/suite.py`.
