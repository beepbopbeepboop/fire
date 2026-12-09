# CODEGEN_async_with_is_lowered_as_sync_with_on_the_stack_switch_path-part2: Accept `@contextlib.asynccontextmanager` on async generators via the `async with` generator-call arm (`coro.py::_async_gen_with_stmts`; pinned by `test_coro_nested_async_capture.py::test_async_gen_call_as_async_with_manager`)

## Goal

`@contextlib.asynccontextmanager`-decorated async generators compile and work on the default (A3 stack-switch) backend when used with `async with`, mirroring the existing sync `@contextlib.contextmanager` exception in `_eligible`.

Today `mojo/middle/coro.py::_eligible_async_common` refuses ANY decorator on a top-level `async def` (`return False, 'decorated'`), so `@contextlib.asynccontextmanager` falls back to a weak `unavailable in compiled mode` stub that prints `<name>: unavailable in compiled mode` and returns `0`. The `async with` lowering then binds that `0` to the alias and runs the body — a silent wrong answer.

Part1 added a generator-call arm to `_gen_stmt_WithStmt` (in `mojo/backend_gimple/emit_stmts.py`) that drives an async-generator handle from `gen._async_gen_api`. This part makes `@contextlib.asynccontextmanager` eligible so that arm is actually reached.

## Acceptance

- `mojo/middle/coro.py::_eligible_async_gen` accepts an async generator whose sole decorator is `contextlib.asynccontextmanager` or `asynccontextmanager`.
- A plain (non-generator) `async def` carrying `@contextlib.asynccontextmanager` is still refused (the decorator is only meaningful on an async generator).
- `@contextlib.asynccontextmanager` with `async with` builds and runs on the default backend with stdout matching CPython's (`enter / body 5 / exit` for the bug doc's headline program).
- No other decorator combinations are newly accepted; the `decorated` refusal string for all other shapes is unchanged.

## Done when

`python3 test_coro_nested_async_capture.py` passes the new `test_asynccontextmanager_with_async_with` function added by this part (the file has a `run_all()` and `__main__` entry, sets `MOJO_CORO=stackswitch`, builds+RUNS real C programs, and asserts on stdout).

The test function builds:

    import asyncio
    import contextlib

    @contextlib.asynccontextmanager
    async def res():
        print("enter")
        yield 5
        print("exit")

    async def main():
        async with res() as v:
            print("body", v)

    asyncio.run(main())

and asserts the compiled program's stdout is `"enter\nbody 5\nexit\n"`.

Run once with the default (stack-switch) backend and once with `MOJO_CORO=cpp` to keep the two backends' behaviour aligned. (The cpp backend already handles `_cpw_async_with`; this part only changes the stack-switch eligibility gate.)

Also assert in the same file that a plain `async def` decorated with `@contextlib.asynccontextmanager` (no yield) is still refused: compile raises and the message contains `decorated`.

## Implementation plan (files and functions)

1. `mojo/middle/coro.py::_eligible_async_common` — extend the `decorated` refusal with the one exception for async GENERATORS only:
     `_only_deco in ('contextlib.asynccontextmanager', 'asynccontextmanager')`
   Mirror the sync `_eligible` exception for `@contextlib.contextmanager` (same `_cm_as_str` reading, same single-decorator rule). The exception is sound for the same reason: the decorator is a no-op on the emitted handle once the `with` lowering drives it via the `async with` generator-call arm (`coro.py::_async_gen_with_stmts`).
   The check must apply only when the function is an async generator — use a parameter or a separate branch in `_eligible_async_gen` so a plain async def is still refused.

2. Tests in `test_coro_nested_async_capture.py` (stack-switch harness):
   - `test_asynccontextmanager_with_async_with`: the headline program above, build+RUN, stdout == CPython's.
   - A refusal assertion: a plain decorated `async def` (no yield) must still be refused.

## Notes

- Depends on the `async with` generator-call arm (`coro.py::_async_gen_with_stmts`, landed with the stack-switch `async with` fix). Do not start until that commit is on master.
- Exception propagation to `__aexit__` args is out of scope here (matches the cpp backend's stated limitation); file a separate doc if needed.
- All other decorators on async generators remain refused.

## Quick test command

```bash
python3 test_coro_nested_async_capture.py
```
