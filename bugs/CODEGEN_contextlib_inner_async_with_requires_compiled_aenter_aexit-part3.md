# CODEGEN: contextlib AsyncContextDecorator.__call__ shape compiles (`async with` in a decorator `inner`)

Part 3 of bugs/hard/CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit.md (see its SPLIT line).
Depends on part1 (vararg `__aexit__` await) and part2 (parameter-callee star-args): this is the integration
shape, and it cannot pass until both land.

## Goal

The exact shape of `Lib/contextlib.py`'s `AsyncContextDecorator.__call__`:

```python
def __call__(self, func):
    async def inner(*args, **kwds):
        async with self._recreate_cm():
            return await func(*args, **kwds)
    return inner
```

must compile on the cpp coroutine backend. Today it falls back with the generic
"cannot compile module: function(s) inner" refusal (measured 2026-12-08), and
the parent doc's refusal text ("`async with` requires compiled async
__aenter__/__aexit__ methods", raised in cpp_core.py) is not what the current
tree reports for this shape.

The first step of this part is the bisection the parent doc asks for: reduce
`Lib/contextlib.py` one function at a time through the module generator to
find which construct produces the refusal, and record the minimal source in
this doc before changing code. A simple method-manager shape
(`async with self._recreate_cm()` in an `async def` method, with no
decorator and no parameter callee) already compiles today, so the trigger is
the decorator-closure form, not `async with` on a method result alone.

## Acceptance

`compile_to_gimple_with_cpp` on the decorator shape below returns a non-empty
companion `.cpp` containing `co_await` with no `requires compiled async`
text, and raises nothing:

```python
class Dec:
    def _recreate_cm(self):
        return Ctx()

    def __call__(self, func):
        async def inner(*args, **kwds):
            async with self._recreate_cm():
                return await func(*args, **kwds)
        return inner
```

(`Ctx` has `async def __aenter__(self)` and `async def __aexit__(self, exc_type, exc, tb)`.)

## Done when

Test: `test_regress_codegen_contextlib_async_decorator_shape.py`
Command: `python3 test_regress_codegen_contextlib_async_decorator_shape.py`
(Compile-only; it fails today with `cannot compile module: function(s) inner`.)

## Status (2026-12-08 — bisection measured; blocked on part2)

Bisection through `compile_to_gimple_with_cpp` (MOJO_CORO=cpp, `.tmp/probe.py`, one shape per case):

| case | source shape | result |
|---|---|---|
| A | the full decorator from Acceptance (`async def inner(*args, **kwds)` with `async with self._recreate_cm(): return await func(*args, **kwds)`) | FAILS: `inner` refused; message names `await <call>` (CallExpr) as the unsupported form |
| B | `async def inner(self)` with `async with self._recreate_cm(): return 1` (no parameter callee) | OK, emits `co_await` |
| C | `async def inner(func, *args, **kwds): return await func(*args, **kwds)` (no `async with`) | FAILS with the same refusal |
| D | `async with Ctx(): return await worker()` with a compiled async `worker` | OK |

Conclusion: the `async with` lowering already works for this shape. The
whole refusal is the **await of a parameter callee with star-args**, which is
exactly the part2 defect (case C reproduces it with no `async with` at all).
Part1 (`*exc_details` `__aexit__` arity) is not needed by the Acceptance
shape, because the Acceptance `__aexit__` takes fixed arguments.

So the part3 acceptance cannot pass until part2 lands. Part3 itself adds no
code beyond part2 for this shape. The Done-when test
`test_regress_codegen_contextlib_async_decorator_shape.py` already exists on
master and fails today with `cannot compile module: function(s) inner`, which
is the expected pre-fix state.

Next step once part2 is in master: rerun
`python3 test_regress_codegen_contextlib_async_decorator_shape.py`. If it
passes, delete this doc in the same commit and run
`python3 tools/dangling_doc_refs.py --ratchet`. If the decorator still fails
with the `async with` refusal, reopen the `CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit.md` hard doc's
`__aenter__`/`__aexit__` analysis, since case A is the only shape that
differs from B and C.
