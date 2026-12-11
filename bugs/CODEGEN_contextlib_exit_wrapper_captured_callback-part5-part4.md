# CODEGEN: a return naming the `except ... as` binding in a coroutine body (contextlib exit-wrapper part5-part4)

## Goal

A `return <expr>` that names the exception bound by `except ... as <name>`
inside a compiled coroutine body lowers. `Lib/contextlib.py`'s
`_AsyncGeneratorContextManager.__aexit__` reads the binding in three return
expressions (`return exc is not value`), and `AsyncExitStack.__aexit__` has
the same handler shape.

## Measured (2026-12-10)

Reduced shape, refused (measured with the part3 attribute-assignment wall
neutralised, which is what masks it today):

    async def check(value):
        try:
            await tick()
        except BaseException as exc:
            return exc is not value
        return False

Refusal:

    check: every `return` must carry a value of one consistent supported type

The same handler returning `False` (not naming the binding) compiles, and the
identical comparison outside a handler compiles — the handler-bound name is
simply absent from the declared/inferred map the return walk consults
(`_generator_yield_ctype` via `gimple_exprtypes`, called from
`_gen_cpp_async_unit` in `mojo/backend_gimple/cpp_async.py`). Site of the
raise: `cpp_async.py`, `if value_ctype is None:` above the promise emission.

## Acceptance

The reduced source compiles on the cpp backend: no `cannot compile module`
refusal, a `co_await` is emitted, and `one consistent supported type` is
absent. A body with several handlers (each binding its own name) and a
trailing `return False` must agree on one return ctype.

## Approach

Type the `except ... as <name>` target when the handler is lowered: the
existing exception handling binds it as a word (the same word the thrown
exception travels as), so record it in the same declared map the return walk
reads, exactly as the other boxed-word locals are recorded. The fix belongs
with the handler's own binding, not as a special case inside the return
inference — every consumer of the binding (a call argument, a comparison, an
attribute read) then agrees.

## Done when

Test: `test_regress_codegen_contextlib_part5_p4_except_binding_return.py`

    python3 test_regress_codegen_contextlib_part5_p4_except_binding_return.py

exits 0 and prints PASS for the check `return naming the \`except ... as\`
binding compiles`.

Parent: `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback-part5.md`.
Blocks: `CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part7` (the
module gate).
