# CODEGEN: a nested sync helper called from a coroutine body (contextlib exit-wrapper part5-part6)

## Goal

A nested sync `def` that a compiled COROUTINE body calls compiles, including
one that reads an enclosing local. `Lib/contextlib.py`'s
`AsyncExitStack.__aexit__` defines `_fix_exception_context(new_exc, old_exc)`
(which reads the enclosing `frame_exc`) and calls it from the coroutine.

## Measured (2026-12-10)

Both reduced shapes are refused today:

    async def with_helper():
        def plus_one(x):
            return x + 1
        await tick()
        n = 5
        return plus_one(n)          # unresolved callee 'plus_one(...)'

    async def with_capture():
        k = 7
        def plus_k(x):
            return x + k
        await tick()
        n = 5
        return plus_k(n)            # unresolved callee 'plus_k(...)'

The identical non-capturing helper compiles when the enclosing function is a
GENERATOR: `_cpp_compile_nested_sync_helpers` is called from
`_gen_cpp_generator_unit` (`mojo/backend_gimple/cpp_async.py`) only, never
from `_gen_cpp_async_unit`, so no helper symbol is registered for a coroutine
and the call refuses with `a call to unresolved callee '<name>(...)' is not
supported in a compiled generator/coroutine body`.

## Acceptance

Both reduced sources compile on the cpp backend: no `cannot compile module`
refusal, a `co_await` is emitted, and `unresolved callee` is absent.

## Approach

Reuse the generator unit's pass: call `_cpp_compile_nested_sync_helpers` from
`_gen_cpp_async_unit` with the same arguments (and the same
`gcc_._cpp_reset_unit_state(gen)` ordering) so the helper is emitted as a
`static` C++ function ahead of the coroutine `{impl}` and registered on
`_cpp_nested_helper_syms`. Then extend the helper admission rule for the
capturing form: a helper whose only free names are READ-ONLY locals of the
enclosing coroutine is compiled with those values threaded as extra
parameters at every call site (they are in scope where the call is emitted),
seeded into the helper's `declared` map. A helper that WRITES an enclosing
local, captures by nonlocal/global, or is returned as a closure stays
refused by name — that is the feature-sized case and is out of scope.

## Done when

Test: `test_regress_codegen_contextlib_part5_p6_nested_helper.py`

    python3 test_regress_codegen_contextlib_part5_p6_nested_helper.py

exits 0 and prints both `PASS` lines (plain and capturing nested helper).

Parent: `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback-part5.md`.
Blocks: `CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part7` (the
module gate).
