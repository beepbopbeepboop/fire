# CODEGEN: await of an `async def __aexit__(self, *exc_details)` method with positional args

Part 1 of bugs/hard/CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit.md (see its SPLIT line).

## Goal

The cpp coroutine backend must accept a module that awaits a method declared
`async def __aexit__(self, *exc_details)` with positional arguments,
`await b.__aexit__(1, 2, 3)`, and lower it to a `co_await` on that method's
compiled coroutine. Today the whole module falls back to the generic
"cannot compile module" refusal (measured 2026-12-08), which is the arity
defect the parent doc names as its minimal reproducer.

## Acceptance

`compile_to_gimple_with_cpp` on the reproducer returns a non-empty companion
`.cpp` containing `co_await`, and raises nothing. The reproducer:

```python
class Box:
    async def __aexit__(self, *exc_details):
        return False

async def main_async() -> Int:
    b = Box()
    await b.__aexit__(1, 2, 3)
    return 0
```

## Done when

Test: `test_regress_codegen_async_aexit_vararg_call.py`
Command: `python3 test_regress_codegen_async_aexit_vararg_call.py`
(Compile-only; it fails today with `cannot compile module: function(s) main_async`.)
