# CODEGEN: await of a parameter as callee with star-args inside an `async def`

Part 2 of bugs/hard/CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit.md (see its SPLIT line).

## Goal

The cpp coroutine backend must accept `await cb(*args, **kwds)` where `cb` is
a function parameter (an arbitrary awaitable-producing callable), inside an
`async def`, and lower it through the existing parameter-callee path
(`mojo_dyn_call`-driven, per the parent doc) to a `co_await`. Today the module
falls back to the generic "cannot compile module" refusal (measured
2026-12-08). The parent doc's Verification section claims this shape "now
compiles after the parameter-callee fallback"; the measurement does not
support that claim, so treat the test below as the authority.

## Acceptance

`compile_to_gimple_with_cpp` on the reproducer returns a non-empty companion
`.cpp` containing `co_await`, and raises nothing:

```python
async def inner(cb, *args, **kwds):
    await cb(*args, **kwds)
```

## Done when

Test: `test_regress_codegen_async_param_callee_star_args.py`
Command: `python3 test_regress_codegen_async_param_callee_star_args.py`
(Compile-only; it fails today with `cannot compile module: function(s) inner`.)
