# CODEGEN: `async with` is lowered as a SYNC `with` on the stack-switch backend — Part 1 (lowering arm for struct and async-generator-call managers)

**Status 2026-12-08: scoped, not started.** Split from the hard doc.

## Goal

`async with` is correctly lowered on the default (A3 stack-switch) backend.

For a struct manager with compiled `async def __aenter__`/`__aexit__`:
- The lowering reads `WithStmt.is_async` and adds an async arm before the sync arms.
- It resolves the manager struct, finds compiled async methods in `gen._async_api` under `<Struct>___aenter__` / `<Struct>__aenter__` / `__aenter__` (three-spelling lookup, same as `cpp_core._cpw_async_with`).
- It calls `<aenter_base>_start(<mgr>)`, `<aenter_base>_resume(<handle>)`, binds `item.alias` from `<aenter_base>_value(<handle>)` via `_with_bind_alias`, and registers the item for teardown.
- After the body, it emits `<aexit_base>_start(<mgr>, None, None, None)` + `<aexit_base>_resume(<handle>)`.
- If either compiled method is absent, it REFUSES with a named error — never falls through to the sync arm.

For an async-generator-call manager (`async with gen() as v` where `gen` is an async generator):
- The async arm detects the call to a registered async generator and drives its handle via `gen._async_gen_api` (`__mgco_<name>_start/_resume/_value/_destroy`).
- Same enter/exit sequence: `_start` + `_resume` → bind alias from `_value` → after body, `_start` + `_resume` + `_destroy`.
- This arm is sound because the async generator handle's protocol already matches the context-manager shape (first yield = `__aenter__` value, second resume = `__aexit__`).

## Acceptance

- Struct manager with compiled `async def __aenter__`/`__aexit__` under `async with` builds and runs on the default (stack-switch) backend; stdout matches CPython's output.
- Async-generator-call manager under `async with` builds and runs on the default backend; stdout matches CPython's output.
- A struct manager lacking compiled `__aenter__` or `__aexit__` is REFUSED at compile time with a named error (e.g., "async with requires compiled __aenter__"), instead of silently falling through to sync `with` and running the body with the manager bound to the alias.
- The same tests also pass with `MOJO_CORO=cpp` (C++20-coroutine backend) to keep the two backends' behaviour aligned.

## Done when

`python3 test_coro_nested_async_capture.py` passes the new test functions added by this part (run the file; it has a `run_all()` and `__main__` entry).

The test file will add:
- `test_struct_async_with_aenter_aexit`: struct `CM` with compiled `async def __aenter__`/`__aexit__` used in `async with CM() as v` → prints the returned value.
- `test_async_gen_call_as_async_with_manager`: plain async generator `async def gen(): yield 5` used as `async with gen() as v` → binds the yielded value.
- `test_async_with_manager_missing_aenter_refused`: `async with` over a struct without compiled `__aenter__` → compile-time refusal (checks the refusal message).

Run with default (stack-switch) backend and once with `MOJO_CORO=cpp`.

## Implementation plan (files and functions)

1. `mojo/backend_gimple/emit_stmts.py::_gen_stmt_WithStmt`
   - At the top of the `for item in node.items:` loop, before the generator arms:
     ```python
     if getattr(node, 'is_async', False):
         # resolve struct_name = gimple_exprtypes._struct_name_of(et)
         # if struct_name and methods in gen._async_api:
         #     drive <aenter_base>_start/_resume/_value, bind alias, register for teardown
         # elif <is async-generator call>:
         #     drive gen._async_gen_api[<base>]_start/_resume/_value/_destroy
         # else:
         #     refuse: "async with requires compiled __aenter__/__aexit__ on the manager"
         # continue
     ```
   - Use `gen._struct_method_csym(struct_name, '__aenter__', '')` and `gen._struct_method_csym(struct_name, '__aexit__', '')` to find the method C symbols.
   - For async-generator-call: detect a `CallExpr` whose `func` is an `IdentExpr` naming a function in `gen._async_gen_api`.
   - Mirror `_with_emit_exits`' normal path for teardown: after the body, `<aexit_base>_start(<mgr>, None, None, None)` + `<aexit_base>_resume(<handle>)` (exception propagation to `__aexit__` args is NOT implemented — matches the cpp backend's stated limitation; file propagation gap separately).
   - `_async_api` is keyed by BARE name; confirm the struct qualifier for a method with `gen._struct_method_csym` (same helper the sync method arm uses).

## Quick test command

```bash
python3 test_coro_nested_async_capture.py
```

(Runs the file's `run_all()`, which includes the new async-with test functions.)