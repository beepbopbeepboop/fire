# CODEGEN: awaiting an async method through an instance-field receiver (contextlib exit-wrapper part5-part5)

## Goal

`await self.<field>.<async_method>(args)` lowers in a compiled coroutine
body. `Lib/contextlib.py`'s `_AsyncGeneratorContextManager.__aexit__` does
`await self.gen.athrow(value)`.

## Measured (2026-12-10)

Reduced shape, refused:

    class Gen:
        async def athrow(self, value):
            return None

    class Manager:
        def __init__(self):
            self.gen = Gen()

        async def __aexit__(self, typ, value, traceback):
            await self.gen.athrow(value)
            return False

Refusal:

    __aexit__: only `await asyncio.sleep(<seconds>)`, `await
    asyncio.sock_recv(<fd>)`, or `await <call to another compiled async
    function this module already compiled>` is supported in a compiled async
    function body (got CallExpr)

The SAME call without `await` compiles: the sync member-call arm already
resolves a field receiver's struct type (`struct_field_types`), so only the
await path is missing. Site: `_cpx_await_expr` in
`mojo/backend_gimple/cpp_core.py` — its member-call arm accepts a method of
the enclosing `self`, or of a struct-pointer local, but not of a field.

## Acceptance

The reduced source compiles on the cpp backend: no `cannot compile module`
refusal, a `co_await` is emitted, and `await asyncio.sleep` is absent.

## Approach

Extend the existing `self.<method>(...)` await arm to a `<receiver>.<method>`
receiver resolved the way `_cpx_call_member` already resolves it — the field's
declared struct ctype from `struct_field_types`, cast from the stored word
(`((Gen *)(intptr_t)self->gen)->...`). Call the same compiled async method
entry (`_async_api` maps the method name to its `<base>_start`) and await it;
do not add a second async-call convention. Register the reached struct in
`_cpp_param_struct_names` so its typedef is emitted, as the sibling
`self.<field1>.<field2>` read arm already does.

## Done when

Test: `test_regress_codegen_contextlib_part5_p5_await_field_method.py`

    python3 test_regress_codegen_contextlib_part5_p5_await_field_method.py

exits 0 and prints `PASS  await of an async method through a field compiles`.

Parent: `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback-part5.md`.
Blocks: `CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part7` (the
module gate).
