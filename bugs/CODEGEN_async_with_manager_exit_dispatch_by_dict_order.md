# CODEGEN: `async with` on a manager of unknown static type — the exit/enter unit was picked by dict order

## Status (2026-12-11): refusal landed; correct dispatch still missing

Found while closing the contextlib module wall (parent:
`CODEGEN_contextlib_exit_wrapper_captured_callback-part5-part7`). Before the
`aclose` fix, the module refused before `inner` was ever reached, so this path
was hidden. After it, `AsyncContextDecorator.__call__`'s `inner` compiled with
the WRONG exit:

    int64_t _mg_acm_13;                              // manager type unknown
    _mg_acm_13 = (int64_t)(AsyncContextDecorator__recreate_cm(self));
    ...
    co_await _mojoasync_AbstractAsyncContextManager___aexit___Awaiter{
        _mojoasync_AbstractAsyncContextManager___aexit___impl((int64_t)(intptr_t)(_mg_acm_13), 0, 0, 0).h};

The runtime manager is `_AsyncGeneratorContextManager`, which overrides
`__aexit__`, so the generator's real exit never ran. No refusal was printed.

**Landed (this commit):** `mojo/backend_gimple/cpp_core.py`'s `async with`
lowering no longer scans `_async_api` in dict order for an untyped manager. It
uses `exprtypes.resolve_async_method_api(..., None)`, the rule already used for
an untyped receiver: resolve only when exactly one registered unit carries the
name, otherwise refuse. Test: `test_regress_codegen_async_with_untyped_manager_refuses.py`
(fails before, passes after). `test_gimple_async_runner.py` 40/40.

Effect on the contextlib module (master + branch + the `aclose` fix): the
module now refuses ONLY `inner`, with a named `async with` reason, instead of
compiling it wrongly.

**Still missing:** correct dispatch for the untyped manager, so `inner`
compiles and runs the real exit. Nothing in the registry says which class the
object is at run time.

## Next step (exact)

1. Virtual dispatch on the manager's runtime class. This needs a class word the
   `async with` lowering can read from the object (the codegen already has
   `mojo_type_of` / `mojo_read_type_tag_safe` for `type(x)`, landed in part2),
   and a switch over the candidate `__aexit__`/`__aenter__` units keyed by that
   word. Each candidate's unit is already emitted; the switch only selects one.
   Start by measuring that `_AsyncGeneratorContextManager` instances carry a
   tag `mojo_read_type_tag_safe` returns.
2. Test: extend `test_regress_codegen_async_with_untyped_manager_refuses.py`
   with a RUN check (build and run) that `Sub`'s `__aexit__` runs, not `Base`'s,
   once dispatch is by class. Keep the compile-only refusal assertion until the
   dispatch lands, then replace it.
3. Then `test_regress_codegen_contextlib_part5_module_compiles.py` can pass.
   Do not weaken that test to get it green.

## Related

- `bugs/hard/CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit.md`:
  the earlier `async with` refusal in the same `inner` shape.

## Done when

`python3 test_regress_codegen_async_with_untyped_manager_refuses.py` passes with
the RUN check from step 2, and the contextlib module test prints
`PASS  Lib/contextlib.py compiles as one module`.
