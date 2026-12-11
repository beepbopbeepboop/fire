# CODEGEN: calls through a callable-valued local in a coroutine body (contextlib exit-wrapper part5-part2)

## Goal

A call through a callable held in a LOCAL of a compiled coroutine body
lowers, in all three spellings the async protocol needs: plain call, awaited
call, and `*`-splat call. `Lib/contextlib.py` binds callables to locals twice:
`AsyncExitStack.__aexit__` does `is_sync, cb = self._exit_callbacks.pop()` then
`cb(*exc_details)` / `await cb(*exc_details)`, and `enter_async_context` does
`_enter = cls.__aenter__` then `await _enter(cm)`.

## Measured (2026-12-10)

Three reduced shapes, each refused today (a callable held in a PARAMETER, and
its `*`/`**` form, already compiles through `_cpp_dyn_call_expr`):

    async def run_sync(cbs, x):
        f = cbs.pop()
        r = f(x)              # a call to unresolved callee 'f(...)'

    async def run_await(cbs, x):
        f = cbs.pop()
        r = await f(x)        # only `await asyncio.sleep(...)` ... (got CallExpr)

    async def run_splat(cbs, args):
        f = cbs.pop()
        r = f(*args)          # a `*`/`**`-unpack call argument is not supported

Sites: `_cpp_dyn_call_expr` (its gate requires `e.func.name` in
`_cpp_param_names`/`_cpp_word_locals`/`_cpp_unpacked_call_words`),
`_cpx_call_expr`'s splat refusal, and `_cpx_await_expr`, all in
`mojo/backend_gimple/cpp_core.py`. The local-assignment arm that feeds those
sets (`_cpp_declared` seeding, `cpp_core.py` around the `_cpp_word_locals.add`
cluster) has arms for lambdas, closure factories and tuple-unpacked call
results, but none for a plain `f = <callable-ish expression>` such as
`cbs.pop()` or an attribute read.

## Acceptance

Each of the three reduced sources compiles on the cpp backend: no
`cannot compile module` refusal, a `co_await` in the module the await form
emits, and the respective refusal text absent (`unresolved callee`,
`await asyncio.sleep`, `unpack call argument`).

## Approach

Do not add another name-shaped arm. A call site in a coroutine body whose
callee is an IdentExpr that is a declared WORD local (and does not resolve to
a real function/builtin/struct) is a dynamic call by construction: route it
through `_cpp_dyn_call_expr`'s existing packing, and for `await`, emit that
same call and await its word. Relax `_cpp_dyn_call_expr`'s gate to that
principled condition (a declared word local used as a callee) instead of
maintaining the membership list as the only proof; the runtime
(`mojo_dyn_call`) already raises `TypeError` for a word that is not callable,
so nothing is guessed. The splat refusal must stay for callees that are NOT
callable words (the codecs.py `**kwargs` miscompile it exists for).

## Done when

Test: `test_regress_codegen_contextlib_part5_p2_callable_local_call.py`

    python3 test_regress_codegen_contextlib_part5_p2_callable_local_call.py

exits 0 and prints all three `PASS` lines (sync, awaited and splat call
through a callable-valued local).

Parent: `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback-part5.md`.
Blocks: `CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part7` (the
module gate).
