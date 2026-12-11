# CODEGEN: `await self.<method>(...)` in a compiled async body is refused (contextlib `aclose`)

## Goal

`_AsyncGeneratorContextManager.aclose` in CPython's `Lib/contextlib.py` compiles
through the cpp coroutine backend: `await self.__aexit__(None, None, None)`.
This is the last wall between that module and the parent gate
`CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part7`.

## Measured (2026-12-11)

Integration tree = master + branch `work/bug-codegen-contextlib-exit-wrapper-capt-5`
(commits 9720960ab, 94e3be295) + the sys.exception() patch. Module compile of
`/Users/mrs/net/Python-3.14.6/Lib/contextlib.py` (`do_imports=False`) refuses with
exactly one function left:

    aclose: only `await asyncio.sleep(<seconds>)` (as a bare statement),
    `await asyncio.sock_recv(<fd>)`, or `await <call to another compiled async
    function this module already compiled>` is supported ... (got CallExpr)

`__aexit__` and `enter_async_context` are no longer refused in that tree.

## Where it refuses

`mojo/backend_gimple/cpp_core.py`, the await lowering (`_cpp_await_expr`-area
near the `resolve_async_method_api` arm, ~line 8760-8850). The method arm does
`gimple_exprtypes.resolve_async_method_api(_async_api, member, recv_ct)` and
returns `None` for `self.__aexit__` because the receiver `self` is not typed to a
struct that owns `__aexit__` as an async method in `_async_api`. The fall-through
then reaches the final `raise _UnsupportedAsyncShape` (CallExpr is neither
IdentExpr nor MemberExpr, so the DynAwaiter arm does not apply).

## Next step

1. Confirm why `resolve_async_method_api` misses `self.__aexit__` here: print
   `_m_recv_ct` and the `_async_api` keys containing `__aexit__` for
   `_AsyncGeneratorContextManager`. Expected: the receiver `self` in a method of
   a class whose async methods are registered under `<Class>.<method>` is typed
   as the struct, but the method was registered under a different base.
2. Land the missing resolution (no new representation: the existing
   `{base}_impl(receiver, args)` path is what the arm already emits).
3. Test: `test_regress_codegen_contextlib_aclose_self_await.py`, a two-class
   reduced shape (`class A: async def __aexit__(...)`, `async def aclose(self):
   await self.__aexit__(None, None, None)`), compile-only plus co_await check.

## Done when

`python3 test_regress_codegen_contextlib_part5_module_compiles.py` exits 0 and
prints `PASS  Lib/contextlib.py compiles as one module`, once the other parts are on master.
Parent: `bugs/CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part7.md`.
