# CODEGEN: a method call on an untyped parameter in a coroutine body lowers to `0` (silent miscompile)

## Symptom (measured 2026-12-11)

In a compiled `async def`, a method call whose receiver is an UNTYPED parameter
lowers to the literal `0`, with no refusal:

```python
class Base:
    async def __aenter__(self):
        return self
    async def __aexit__(self, a, b, c):
        return False

class Driver:
    def make(self, k):
        return Base()

async def use(h):          # h: no annotation
    async with h.make(True):
        print("body")
```

Generated C++ (`compile_to_gimple_with_cpp`, `do_imports=False`):

    _mg_acm_2 = (int64_t)(0);

The manager is null at run time. The program then runs `__aenter__` on 0 and
`__aexit__` on 0, and the body runs with no real manager. The same call through a
TYPED receiver (a local `d = Driver()`, or `self` in a method) lowers correctly to
`Driver_make(...)`, so the defect is the untyped-receiver resolution of the
method call inside a coroutine body.

## Expected

Either the call resolves to the single `Driver.make` (the only class in the module
that defines `make`), or the shape is refused with a named reason. A silent `0`
is the failure.

## Where

The receiver-typed method-call arm in the coroutine call lowering
(`mojo/backend_gimple/cpp_core.py`, the `_cpp_expr` path for a `CallExpr` whose
`func` is a `MemberExpr`). Start by checking why `_infer_simple_expr_ctype`'s
answer for the untyped receiver falls through to the `(int64_t)(0)` default
instead of the unique-owner rule `exprtypes.resolve_async_method_api` already uses
for the protocol names.

## Next step (exact)

1. Confirm the same `h.make(True)` in a plain (non-async) function is also `0`
   or resolves (one call of `_gen_gimple` on a `def use(h): return h.make(True)`).
2. Find the arm that emits `(int64_t)(0)` for a MemberExpr call on an
   untyped receiver in the coroutine path.
3. Regression test next to `test_regress_codegen_async_with_untyped_manager_dispatch.py`:
   a RUN check (build and run, compare stdout with CPython) of the reproducer
   with the body printing a value. It must fail before the fix (the body does
   not run as CPython's does, or the program faults on the null manager).
4. Fix: resolve the unique owner (the same unique-or-refuse rule), or refuse the
   shape with a named reason. Never emit `0`.

Found while landing the `async with` untyped-manager dispatch
(`test_regress_codegen_async_with_untyped_manager_dispatch.py`), which had to use a
typed receiver in its RUN source to avoid this.
