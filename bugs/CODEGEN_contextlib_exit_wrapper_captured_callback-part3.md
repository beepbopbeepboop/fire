# CODEGEN: attribute assignment target in a compiled coroutine body (contextlib exit-wrapper part3)

## Goal

`obj.attr = value` inside a compiled `async def` lowers instead of refusing. Two `__aexit__` bodies in CPython's `Lib/contextlib.py` do this, and both are among the refusals keeping the module on the interpreter fallback.

## Measured (2026-12-10)

Minimal shape, refused:

    async def tick(): pass
    class Box: pass
    async def set_tb(o, v):
        await tick()
        o.a = v
        return 0

Refusal: `only a plain identifier assignment target is supported`, raised at `mojo/backend_gimple/cpp_core.py` (around line 10244, in the coroutine assignment lowering).

Sites in `Lib/contextlib.py` (CPython 3.14.6):

- `AsyncExitStack.__aexit__` (around line 716): `new_exc.__context__ = old_exc` inside the nested `_fix_exception_context`, and `exc.__context__ = fixed_ctx`.
- `_AsyncGeneratorContextManager.__aexit__` (around line 218): `exc.__traceback__ = traceback` and `value.__traceback__ = traceback`.

The `__aexit__` refusals are what stop `AsyncExitStack.aclose` from compiling: its minimal shape compiles when `__aexit__` is compiled, and the module reports `aclose` only as a consequence. Expect `aclose` to clear with this part; part5 is the check.

## Acceptance

The coroutine above compiles on the cpp backend: no `cannot compile module` refusal, a `co_await` is emitted, and the refusal text `plain identifier assignment target` is absent.

## Approach

The sync path already emits attribute assignment targets. Route the coroutine's assignment through that same emission for the `IdentExpr`-base attribute target, rather than writing a second attribute store (CLAUDE.md: consolidate duplicates). Keep the refusal for shapes that really have no representation (subscript-of-attribute chains etc.) and name them in the refusal, so an unhandled target is still refused honestly.

## Done when

Test: `test_regress_codegen_contextlib_part3_attr_assign.py`

    python3 test_regress_codegen_contextlib_part3_attr_assign.py

exits 0 and prints `PASS  attribute assignment target in a coroutine body compiles`.

Parent: `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md`.
