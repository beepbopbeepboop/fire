# CODEGEN_contextlib_aexit_dynamic_await_on_async_generator-part4: `await x.athrow(exc)` on an async generator

Part 4 of 6 of the split replan of
`bugs/hard/CODEGEN_contextlib_aexit_dynamic_await_on_async_generator.md`.
Depends on part 2 (the generator value and its runtime record).

## Goal

`await x.athrow(exc)` throws `exc` at the generator's current suspension point
and returns the next value the generator yields:

- if the generator has a matching `except` handler that yields, that yielded
  value is the result of the await;
- if the generator lets the exception propagate, the exception reaches the
  awaiting caller as a catchable exception;
- if the generator is already finished, `StopAsyncIteration` is raised.

`x` may be a local or a field; its static generator type is not required.

## Current behaviour (measured 2026-12-08)

```python
class Ctx:
    def __init__(self):
        self.gen = agen()
    async def done(self, value):
        await self.gen.athrow(value)
```

is refused with the generic await message:

```
Unsupported shape(s): done: only `await asyncio.sleep(<seconds>)` (as a bare
statement), `await asyncio.sock_recv(<fd>)`, or `await <call to another
compiled async function this module already compiled>` is supported in a
compiled async function body (got CallExpr).
```

## Acceptance

Three programs, each compiled **and run**:

1. catch-and-yield, direct constructor argument

   ```mojo
   async def agen():
       try:
           yield 1
       except ValueError:
           yield 42
       yield 2

   async def main_co() -> Int:
       g = agen()
       a = await anext(g)
       b = await g.athrow(ValueError("boom"))
       return b
   ```

   prints `42\n`.

2. held exception value (the shape contextlib uses): construct the value first
   (`e = ValueError("boom")`) and pass it (`v = await g.athrow(e)`); the
   generator's `except ValueError` catches it and yields 7. Prints `7\n`.

3. propagation and exhaustion:

   ```mojo
   async def agen():
       yield 1
   ```

   `try: x = await g.athrow(ValueError("boom"))` with no handler in the
   generator reaches the caller's `except ValueError` and prints `prop`; a
   second `athrow` on the now-finished generator raises `StopAsyncIteration`,
   caught and printed as `stop`. Expected stdout `prop\nstop\n`.

## Done when

`python3 test_codegen_dyn_await_athrow.py`

New file `test_codegen_dyn_await_athrow.py` (do **not** register it in
`tools/suite.py`): compile/build/run the three programs with the
`_build_async_program` harness from
`test_regress_codegen_async_with_aenter_boxed.py` and assert the exact stdout
above. Expected cost about 4-6 s, under 1 GB.

## Implementation notes

- Extend part 2's generator record with `athrow(void *handle, _MojoCppExc exc)`.
  The thunk stores the exception in the promise's `exc` / `exc_pending` fields
  and resumes the generator on the ready queue, exactly like `close` in part 3.
- On resume, distinguish three outcomes, all readable from the existing promise
  (`cpp_async.py` ~4249-4268 and `_AnextAwaiter::await_resume`, ~4298-4305):
  - the generator yielded -> return `current_value`;
  - the generator finished -> raise
    `_MojoCppExc{_exc_type_id('StopAsyncIteration'), ...}`;
  - the generator propagated the injected exception -> rethrow it into the
    awaiting body (the existing `exc_pending` rethrow path).
- Exception-representation caveat, already true of this codegen and **not** to
  be redesigned here: an exception constructor used as a *value* is only its
  message (`char *`) — `cpp_core.py` ~6453-6475, `_cpp_exc_ctor_value`. So:
  - when the argument to `athrow` is syntactically an exception constructor
    (`athrow(ValueError("boom"))`), the lowering can emit a **tagged**
    `_MojoCppExc` the same way `_cpp_raise_stmt` does for `raise
    ValueError("x")`;
  - when it is a held value (`e = ValueError(...); athrow(e)`, which is what
    `__aexit__` receives), the tag is gone and the injection is untagged (0),
    which the established lenient rule lets the first typed handler match
    (`_cpp_try_stmt`, `cpp_core.py` ~13369). This is enough for the parent
    bug's `__aexit__`; preserving the tag through an exception-valued variable
    is a separate exception-model project, not this part.
- Keep the argument lowering out of `athrow`'s own call path: parse
  `x.athrow(<arg>)` in `_cpx_await_expr` (or the shared call lowering) before
  generic method-call resolution, as with `anext` in part 2.

## Out of scope

- Tagged exception values as variables (see the caveat above).
- `aclose` on the same generator after `athrow` — parts 3 and 6 compose them,
  but this part only has to make `athrow` itself behave.
- The `except RuntimeError`, `except BaseException`, and identity checks
  (`exc is not value`) in `_AsyncGeneratorContextManager.__aexit__`; those are
  part 6's integration surface, and use the same exception machinery.
