# CODEGEN_contextlib_aexit_dynamic_await_on_async_generator-part6: `_AsyncGeneratorContextManager.__aexit__`-shaped body compiles and runs end to end

Part 6 of 6 of the split replan of
`bugs/hard/CODEGEN_contextlib_aexit_dynamic_await_on_async_generator.md`.
Depends on parts 1-5; this is the integration part, not new machinery.

## Goal

A class whose `__aexit__` is the contextlib body — `await anext(self.gen)` in
the no-exception branch, `await self.gen.athrow(value)` in the exception
branch, and `await self.gen.aclose()` inside a `finally:` — compiles as an
async method and runs correctly through the compiled `async with` protocol.
The generator is held in the field `self.gen` and its type is not statically
known to the method.

The parent bug's exact refusal must be gone:

```
Unsupported shape(s): __aexit__: only `await asyncio.sleep(<seconds>)` (as a
bare statement), `await asyncio.sock_recv(<fd>)`, or `await <call to another
compiled async function this module already compiled>` is supported in a
compiled async function body (got CallExpr).
```

## Acceptance

Two programs, each compiled **and run**. Their class is the same in both; only
the generator and the driver differ.

```mojo
import asyncio

async def agen_ok():
    yield 1

class AGCM:
    def __init__(self):
        self.gen = agen_ok()
    async def __aenter__(self) -> Int:
        return await anext(self.gen)
    async def __aexit__(self, typ, value, traceback) -> Bool:
        if typ is None:
            try:
                await anext(self.gen)
            except StopAsyncIteration:
                return False
            else:
                try:
                    raise RuntimeError("generator didn't stop")
                finally:
                    await self.gen.aclose()
        else:
            try:
                await self.gen.athrow(value)
            except StopAsyncIteration:
                return False
            finally:
                await self.gen.aclose()
        return True
```

1. generator stops on the second `anext` (`agen_ok`), driver

   ```mojo
   async def drive() -> Int:
       async with AGCM() as v:
           print(v)
       return 0

   def main():
       print(asyncio.run(drive()))
   ```

   prints `1\n0\n` (the `StopAsyncIteration` path returns `False`).

2. generator does not stop (`agen_nostop` yields 1 then 2, and

   ```mojo
   except GeneratorExit:
       print("closed")
       raise
   ```

   around the yields), driver wraps the `async with` in
   `try: ... except RuntimeError: print("caught")`. Prints
   `1\nclosed\ncaught\n0\n`: the `else:`/`raise RuntimeError` path runs, the
   `finally:` `aclose` runs `GeneratorExit` (printing `closed`), and the
   `RuntimeError` still reaches the caller.

The `else:` (non-`None` `typ`) branch is compiled by both programs; this
backend's `async with` lowering calls `__aexit__(mgr, 0, 0, 0)`, so its runtime
behaviour is covered by part 4's own test, not here.

## Done when

`python3 test_codegen_contextlib_aexit_asyncgen.py`

New file `test_codegen_contextlib_aexit_asyncgen.py` (do **not** register it
in `tools/suite.py`): compile both programs with
`gimple_codegen.compile_to_gimple_with_cpp`, build them with the
`_build_async_program` harness from
`test_regress_codegen_async_with_aenter_boxed.py`, run them, and assert
`rc == 0` plus the exact stdout above. Both compiles must succeed — today the
first one fails with the parent refusal. Expected cost about 6-8 s, under 1 GB.

## Notes

- Requires all of: part 1 (stored-handle await), part 2 (`anext`), part 3
  (`aclose`), part 4 (`athrow`), part 5 (`await` in `finally`). Do not start
  before those are on master.
- The compiled `async with` protocol is the one caller that can invoke these
  methods today; awaiting an async method with a receiver
  (`await m.__aexit__(...)`) is a separate unsupported shape and is
  deliberately not used here. `test_regress_codegen_async_with_aenter_boxed.py`
  is the precedent that this protocol works for same-module compiled methods.
- `func(*args, **kwds)` in the real `__init__` is **not** part of this test and
  belongs to `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md`.
  `__aenter__`/`__aexit__` dispatch through `async with` belongs to
  `bugs/hard/CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit.md`
  but is used here only as an existing, working driver.
- The original doc's "Verification" program uses
  `class Gen: async def aclose(self): pass` and `self.gen = Gen()`, which is
  not an async generator and cannot satisfy `anext`; this part replaces it
  with a real `async def ... yield` generator, as required for a runtime
  observation. Do not copy the original stub into the test.
- Do not run the full `Lib/contextlib.py` compile as this part's test: that
  module is blocked by the sibling docs above and by unrelated module errors.
  The self-contained class above is the part's whole subject.
