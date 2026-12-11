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

## Status (2026-12-11): partially fixed

**Landed:** `_cpx_call_member` (`mojo/backend_gimple/cpp_core.py`) now resolves a
method call on an UNTYPED PARAMETER receiver by its unique owner. The call
lowers to `Owner_member((Owner *)(intptr_t)(h), ...)`, the same call a typed
receiver lowers to, and the owner's struct layout is registered in
`_cpp_param_struct_names`. Two cases that used to return `(int64_t)(0)` are now
honest:

- two or more compiled classes define the method: refused with a named reason;
- the unique owner's method is a generator/async method: refused with a named
  reason (it needs coroutine construction an untyped receiver cannot supply).

Regression test: `test_regress_codegen_coro_untyped_param_method_call.py`
(compile checks for the unique owner and the ambiguous refusal, plus a build-and-RUN
against CPython with a body that prints from `Driver.make`, so skipping the call is
visible). It fails before the fix (`_mg_acm_2 = (int64_t)(0);`, RUN output missing
`make`) and passes after. `test_regress_codegen_async_with_untyped_manager_dispatch.py`
and `test_gimple_cpp_core_arms.py` still pass.

**Still open:** a receiver whose method has NO compiled owner in the module
(`async def use(h): async with h.frobnicate(True): ...`) still lowers to
`(int64_t)(0)` through the opaque-scalar stub below the new arm. Measured
2026-12-11. The stub is shared with elided module-level locals such as
`root_logger.addHandler(...)` (BACKLOG-CODEGEN), so the no-owner case cannot be
changed without a decision.

**Next step:** decide the no-owner rule for an untyped PARAMETER receiver:
(a) refuse with a named reason, or (b) emit the runtime dynamic dispatch the
ordinary GIMPLE path uses (`_mojo_dispatch_getattr` + `mojo_maybe_bound_call_N`,
as `def plain(h): return h.make(True)` already lowers). Then run the stdlib
compile before and after and compare the `skip`/`U` counts, because a refusal
can turn a currently compiled generator into an unexpected failure. Restrict the
change to `_cpp_param_names` receivers so elided module locals keep the stub.
