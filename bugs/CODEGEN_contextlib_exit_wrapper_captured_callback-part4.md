# CODEGEN: `async def __aenter__` returning a field of self (contextlib exit-wrapper part4)

## Goal

An `async def __aenter__` whose return value is a field of `self` (`return self.thing`) compiles on the cpp coroutine backend. Two such methods in CPython's `Lib/contextlib.py` keep the module on the interpreter fallback.

## Measured (2026-12-10)

Sites in `Lib/contextlib.py` (CPython 3.14.6):

- `aclosing.__aenter__` (around line 387): `return self.thing`, where `thing` is set in `__init__` from a parameter.
- `nullcontext.__aenter__` (around line 795): `return self.enter_result`, set in `__init__` from a parameter.

The module-level refusal for both is `every \`return\` must carry a value of one consistent supported type`. Returning `self` is fine: the minimal `return self` shape compiles. The refusal comes from the field's type not being known at the return statement, because `__init__` stores an untyped parameter.

A standalone probe of the `Wrap` shape in `test_regress_codegen_contextlib_part4_aenter_field_return.py` refuses with the generic "suspend/resume" message, not the "one consistent supported type" text. The specific reason is in the `Unsupported shape(s):` tail of the refusal, so reproduce with the real module's `aclosing` class (the module compile in part5 shows that tail) before choosing the fix.

## Acceptance

The test's `Wrap` class compiles on the cpp backend: no `cannot compile module` refusal, a `co_await` is emitted, and the text `one consistent supported type` is absent.

## Approach

Decide the return type of an async method from the field's inferred type when it is known, and otherwise from the untyped (boxed word) representation the sync `__enter__` path already uses for a returned field. Reuse the existing return-type inference (`gimple_codegen` / `resolve_shared`) rather than adding a coroutine-only inference; if the sync path already returns an untyped field, the coroutine must match it. A field that stays untyped should lower to the same word representation, not be refused.

## Done when

Test: `test_regress_codegen_contextlib_part4_aenter_field_return.py`

    python3 test_regress_codegen_contextlib_part4_aenter_field_return.py

exits 0 and prints `PASS  __aenter__ returning self.<field> compiles`.

Parent: `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md`.
