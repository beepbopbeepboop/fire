# CODEGEN: builtin `type(x)` in a compiled coroutine body (contextlib exit-wrapper part2)

## Goal

A coroutine that calls the builtin `type(x)` and awaits compiles on the cpp coroutine backend. This is the `cls = type(cm)` line of `AsyncExitStack.enter_async_context` in CPython's `Lib/contextlib.py`, which is one of the four refusals keeping that module on the interpreter fallback.

## Measured (2026-12-10)

Minimal shape, refused:

    async def tick(): pass
    async def enter_one(x):
        cls = type(x)
        await tick()
        return 1

Refusal: `call to unresolved callee 'type(...)' is not supported in a compiled generator/coroutine body`. The module-level refusal for `contextlib.py` names `enter_async_context` for this reason.

The sync path already handles `type` as a builtin: `mojo/backend_gimple/emit_calls.py` (around lines 2696-2728 and 5056) and `cpp_core.py` (around line 6055). The coroutine callee resolver does not reach that handling.

## Acceptance

The coroutine above compiles on the cpp backend: no `cannot compile module` refusal, a `co_await` is emitted, and `enter_one` does not mention `unresolved callee`.

## Approach

Find where the coroutine body resolves a call's callee and add the builtin `type(x)` case the sync path already has. Reuse the sync emission; do not add a second copy of the `type` lowering (CLAUDE.md: consolidate duplicates). Only `type(x)` in the one-argument form is in scope here. `cls.__aenter__` attribute reads on the class value are not: part5 reports whether they still refuse once this lands.

## Done when

Test: `test_regress_codegen_contextlib_part2_type_builtin.py`

    python3 test_regress_codegen_contextlib_part2_type_builtin.py

exits 0 and prints `PASS  type(x) builtin in a coroutine body compiles`.

Parent: `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md`.
