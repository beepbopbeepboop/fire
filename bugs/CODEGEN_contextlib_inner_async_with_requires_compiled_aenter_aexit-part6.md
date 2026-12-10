# CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part6: exception-typed arguments to a directly-called async method are not boxed (a class arrives as None; an instance arrives as its message string)

Part 6 of the split replan of
`bugs/hard/CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit.md`.
Found while probing the `__aexit__` shapes above. The async-with
*protocol* path is unaffected (it passes compiler-generated exc words;
`test_codegen_contextlib_aexit_asyncgen.py` passes) — this is the
*direct call* path, `await ctx.__aexit__(...)`, which is how user code
(and `contextlib` internals that call `__aexit__` by hand) drives it.

## Goal

```mojo
class Ctx:
    async def __aexit__(self, typ, value, traceback):
        if typ is None:
            print("branch-none")
        else:
            print("branch-some")
        return False

async def main_co():
    ctx = Ctx()
    await ctx.__aexit__(ValueError, None, None)
    await ctx.__aexit__(None, None, None)
```

prints `branch-some\nbranch-none\n`, matching CPython; and the
instance form `await ctx.__aexit__(ValueError, ValueError("boom"), None)`
compiles and prints `branch-some\n`.

## Current behaviour (measured 2026-12-10)

- Class argument: compiles, runs, branches wrong —
  `branch-none\nbranch-none\n`. The `ValueError` class identifier
  lowers to the word `0` (boxing-None) at the async-method call site,
  so `typ is None` is true inside the callee.
- Instance argument: fails at g++ —
  `prog_async.cpp:342:116: error: invalid conversion from 'const char*'
  to 'int64_t'`, at a call site shaped
  `_mojoasync_Ctx___aexit___impl((int64_t)(intptr_t)(ctx), (int64_t)0, "boom", 0)`.
  The exception-constructor call lowers to its message string literal
  and that literal is passed raw where the impl's `int64_t` parameter
  expects a boxed word.

Both are the same root: argument lowering for a direct call to an
async-method impl converts each argument to the impl's word type
without boxing exception values the way the sync call path does.

## Acceptance

Both programs above, compiled and run, print the CPython output
(`branch-some\nbranch-none\n` and `branch-some\n` respectively).

## Done when

`python3 test_codegen_async_method_exc_args.py` — new file, not
registered in `tools/suite.py`. Reuse `_build_async_program` from
`test_regress_codegen_async_with_aenter_boxed.py`; assert exact stdout
for both programs. `test_codegen_contextlib_aexit_asyncgen.py` must
still pass (the protocol path must not change spelling).

## Implementation notes

- First isolate by calling the same shapes through a *sync* method of
  the same class: if sync calls box correctly, the defect is local to
  the async-impl argument conversion (search `cpp_core.py` /
  `cpp_async.py` for where `await <method>(...)` args become impl-call
  operands; the `(int64_t)0` for a class name and the raw `"boom"` for
  a ctor call are the two emissions to find).
- The boxing to reuse is whatever the sync path emits for an exception
  class (a type word) and an exception instance (a boxed exc value) —
  do not invent a second representation; the callee's `typ is None`
  test compares against the boxing-None word, so the class word must
  simply be non-zero and stable.
- ValueError-typed parameters are word-typed in the impl signature
  (`int64_t` per parameter), so the fix is entirely at the call site.

## Out of scope

- Vararg `__aexit__` through the protocol (part 5).
- Receiver typing (part 4).
- Non-`__aexit__` async methods with exception arguments are the same
  call site; if the fix is in the shared conversion, they come along —
  do not special-case `__aexit__`.

## Status (2026-12-10)

Filed from measurement. Not started.
