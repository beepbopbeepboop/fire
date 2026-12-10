# CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part5: `async with` calls a vararg `__aexit__(self, *exc)` with three word arguments

Part 5 of the split replan of
`bugs/hard/CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit.md`.
The direct-await vararg shape (part 1,
`test_regress_codegen_async_aexit_vararg_call.py`) is landed; the
parent doc's step-0 reproducer (`await b.__aexit__(1, 2, 3)`) compiles
and runs today. The remaining defect is the async-with *protocol*
emission path, which never consults the callee's signature.

## Goal

`async with` over a manager whose `__aexit__` is vararg:

```mojo
class Box:
    async def __aenter__(self):
        return self
    async def __aexit__(self, *exc_details):
        print("aexit", len(exc_details))
        return False

async def main_co():
    async with Box():
        print("body")
```

prints `body\naexit 3\ndone\n` (with a trailing `print("done")`),
matching CPython.

## Current behaviour (measured 2026-12-10)

The program above fails at g++:

```
prog_async.cpp:460:83: error: too many arguments to function
  '_mojoasync_Box___aexit___Task _mojoasync_Box___aexit___impl(int64_t, MojoList*)'
    (void)(co_await _mojoasync_Box___aexit___Awaiter{
        _mojoasync_Box___aexit___impl((int64_t)(intptr_t)(_mg_acm_2), 0, 0, 0).h});
```

The vararg unit takes `(self, MojoList *)` — the packed exc tuple — but
the protocol emission unconditionally passes the three exc words
`(typ, value, tb)`. On the normal-exit path those are the constants
`0, 0, 0`; on the exception path they are the real words, and a vararg
`__aexit__` must receive them packed as a list, exactly as the
direct-call path packs `*args` (which works: `await b.__aexit__(1, 2, 3)`
prints `aexit 3`).

## Acceptance

The program above, compiled and run, prints `body\naexit 3\ndone\n`;
and the exception-path variant (body raises, `__aexit__` prints the
packed length) prints the same count with the exception propagating.

## Done when

`python3 test_codegen_async_with_vararg_aexit.py` — new file, not
registered in `tools/suite.py`. Reuse `_build_async_program` from
`test_regress_codegen_async_with_aenter_boxed.py`; assert exact stdout
for both paths. `test_regress_codegen_async_aexit_vararg_call.py`
(part 1, direct await) and
`test_codegen_contextlib_aexit_asyncgen.py` (fixed-arity protocol) must
still pass.

## Implementation notes

- The emission site is `_cpw_async_with` (`mojo/backend_gimple/cpp_async.py`),
  which builds the `__aexit__` impl call from the manager's method
  entry. It already resolves the method (that is how it found the
  vararg unit), so the signature — vararg vs fixed arity — is available
  at the same decision point.
- Fixed arity: keep today's `(self, typ, value, tb)` words.
- Vararg: pack the three words into a `MojoList *` the way the
  direct-call vararg path does (find that packing in `_cpx_await_expr` /
  the awaiter construction in `cpp_core.py` and reuse it — do not grow
  a second packer). The packed list must hold the *actual* exc words on
  the exception path, not the normal-path zeros.
- `__aenter__` has the same shape in principle (`*args` on `__aenter__`
  is pathological); check whether the enter emission shares the defect
  and fix both if the code is shared, else file what remains.

## Out of scope

- Receiver typing for `self._recreate_cm()` (part 4).
- Exception-typed arguments to async methods (part 6) — note the
  protocol path passes exc *words* it already holds, so it does not
  depend on part 6's call-site boxing.

## Status (2026-12-10)

Filed from measurement. Not started.
