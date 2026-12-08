SPLIT: CODEGEN_async_with_is_lowered_as_sync_with_on_the_stack_switch_path-part2 (part1 landed: struct and async-generator-call `async with` lowered on the stack-switch path, pinned by test_coro_nested_async_capture.py)

# CODEGEN: `async with` is lowered as a SYNC `with` on the stack-switch backend

**Status 2026-12-05: scoped, not started.** Found while closing the async
`MojoGenerator` declaration-order family (`61cb7b6a6`). Two independent gaps,
measured below; the second is the one this doc is named for and it is a
silent wrong answer, not a refusal.

## Symptom

The default (A3 stack-switch) pipeline accepts `async with` and runs the body
while never calling `__aenter__` or `__aexit__`. The `as` target is bound to
the manager itself, so a real `@contextlib.asynccontextmanager` yields `0`:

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

CPython prints `enter / body 5 / exit`. This tree (default backend) prints

    res: unavailable in compiled modebody 0

i.e. `res` was never compiled (a weak `unavailable in compiled mode` stub),
and `async with` became a sync `with` whose `as` target is the stub's `0`.
No error, exit 0.

The same happens for a struct that really defines the protocol:

    class CM:
        async def __aenter__(self):
            return 7
        async def __aexit__(self, a, b, c):
            return 0

    async def main():
        async with CM() as v:
            print(v)

The emitted C contains `/* with: __enter__ (CM) */` and
`/* with: __exit__ (CM) */` and never references
`__mgco_CM___aenter___start` / `__mgco_CM___aexit___start`, even though the
trampolines for both are emitted in the same unit.

## Gap 1 — `WithStmt.is_async` is ignored in the lowering

`fire_compiler.py` already records the distinction
(`WithStmt.is_async: bool`, "True for `async with`"), and
`cpp_core._cpw_async_with` implements the protocol on the C++20 backend
(`co_await __aenter__`, run the body, `co_await __aexit__`; it requires
compiled `__aenter__`/`__aexit__` and refuses by name otherwise).
`mojo/backend_gimple/emit_stmts.py::_gen_stmt_WithStmt` never reads
`node.is_async`: its arms are, in order, a `@contextlib.contextmanager`
generator handle (`gen._generator_var_api`), a generic generator handle
(`mojo_gen_cm_enter`), and the ordinary sync `__enter__`/`__exit__` calls.
An `async with` node therefore falls through to the sync arm.

`test_async_with_lock_guard.py` pins `MOJO_CORO=cpp` at import
(`os.environ.setdefault('MOJO_CORO', 'cpp')`), which is why the
stack-switch gap is invisible to the coroutine bucket. No registered test
builds `async with` on the default backend.

## Gap 2 — `@contextlib.asynccontextmanager` is refused as `decorated`

`mojo/middle/coro.py::_eligible_async_common` refuses ANY decorator on a
top-level `async def` (`return False, 'decorated'`). The sync generator twin
(`_eligible`) makes exactly one exception, `@contextlib.contextmanager`,
because `_gen_stmt_WithStmt`'s generator arm already implements that
protocol by driving the handle. There is no async analogue, so
`@contextlib.asynccontextmanager` falls back to a weak stub that prints
`<name>: unavailable in compiled mode` and returns `0`.

Supporting it needs BOTH gap 1 and a generator-as-async-CM arm: an async
generator handle is driven by `<base>_start` / `_resume` / `_value`
(`__mgco_<name>_*` in the stack-switch path; the tag channel is already
there — `mojo_gen_last_yield_kind`), so `__aenter__` is "resume to the first
yield, take `_value`" and `__aexit__` is "resume again, then destroy". That is
the same shape the sync arm already implements for `@contextmanager`, one
protocol level down.

## Implementation plan (ordered; files and functions named)

1. **Read the flag, add an async arm** —
   `mojo/backend_gimple/emit_stmts.py::_gen_stmt_WithStmt`, before the sync
   arms:
   - `if getattr(node, 'is_async', False):` resolve the manager struct
     (`gimple_exprtypes._struct_name_of(et)`), then find its compiled async
     methods in `gen._async_api` under `<Struct>___aenter__` /
     `<Struct>__aenter__` / `__aenter__` (the same three-spelling lookup
     `cpp_core._cpw_async_with` uses). Refuse with a named error when either
     is absent — never fall through to the sync arm.
   - Call `<aenter_base>_start(<mgr>)`, `<aenter_base>_resume(<handle>)`,
     bind `item.alias` from `<aenter_base>_value(<handle>)` (the same
     `_with_bind_alias` the generator arm uses), and register the item for
     teardown. Mirror `_with_emit_exits`' normal path: after the body,
     `<aexit_base>_start(<mgr>, None, None, None)` +
     `<aexit_base>_resume(<handle>)`. Exceptions in the body are NOT
     propagated to `__aexit__` in the cpp backend either ("not fully
     propagated to `__aexit__` args in this narrow lowering"); match that
     stated limitation first, and file the propagation gap separately rather
     than half-implementing it.
   - `_async_api` is keyed by BARE name (`module_gen` seeds
     `self._async_api[s.name]`), and methods are seeded too; confirm the
     struct qualifier for a method with the same helper the sync method arm
     uses (`gen._struct_method_csym`).
2. **Accept the decorator** — `mojo/middle/coro.py::_eligible_async_common`,
   extend the `decorated` refusal with the one exception
   `_only_deco in ('contextlib.asynccontextmanager', 'asynccontextmanager')`
   for an async GENERATOR only (not for a plain `async def`), mirroring the
   sync `_eligible` exception. The exception is sound for the same reason:
   the decorator is a no-op on the emitted handle once the `with` lowering
   drives it.
3. **Make the `async with` arm accept an async-generator call as the
   manager** — the async-generator API table is `gen._async_gen_api`
   (`module_gen`: `self._async_gen_api[s.name] = {... 'base': base ...}`),
   with `__mgco_<name>_start/_resume/_value/_destroy`. Drive it exactly as in
   (1) but with the generator bases and no manager receiver.
4. **Tests** (`test_gimple_async_runner.py` already owns build-and-RUN
   compiled-path async; `test_async_with_lock_guard.py` pins cpp):
   - a struct with compiled `async def __aenter__/__aexit__` under
     `async with`, build+RUN, stdout == CPython's (this alone fails today
     with the sync-with lowering);
   - `@contextlib.asynccontextmanager` with `async with`, build+RUN, stdout
     == CPython's (`enter / body 5 / exit`);
   - a negative: an `async with` manager with no compiled `__aenter__` must
     REFUSE, not silently run the body (pins that the sync fall-through is
     gone).
   Run each once with the default backend and once with `MOJO_CORO=cpp` to
   keep the two backends' behaviour aligned.

## Verification baseline this doc is starting from

    tools/suite.py coroutine                    14 passed, 0 failed
    test_gimple_generator_runner.py            510 passed, 4 failed
                                               (all four pre-existing and
                                               unrelated: a SIGSEGV,
                                               nested-tuple slots, the cpp
                                               path, path-join semantics)
    test_async_with_lock_guard.py              3 passed (MOJO_CORO=cpp)
    async-with-asynccontextmanager, default    prints `body 0`, exit 0  <-- this bug
