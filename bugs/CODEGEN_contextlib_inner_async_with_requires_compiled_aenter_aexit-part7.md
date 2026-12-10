# CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part7: calling a struct instance through `__call__` inside a coroutine body is refused

Part 7 of the split replan of
`bugs/hard/CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit.md`.
Parts 1–6 are landed and their docs deleted (part 6: exception-argument
boxing, 2026-12-10). What remains between those parts and the real
`contextlib` decorator shape end-to-end is the application of the
decorator itself: `d(foo)` inside an async body.

## Goal

```mojo
import asyncio

class Ctx:
    async def __aenter__(self):
        return self
    async def __aexit__(self, exc_type, exc, tb):
        return False

class Dec:
    def _recreate_cm(self):
        return Ctx()
    def __call__(self, func):
        async def inner(*args, **kwds):
            async with self._recreate_cm():
                return await func(*args, **kwds)
        return inner

async def foo(a, b):
    return a + b

async def main_co():
    d = Dec()
    decorated = d(foo)
    v = await decorated(20, 22)
    print(v)

def main():
    asyncio.run(main_co())
```

prints `42\n`, matching CPython. This is the part-3 test's shape
(`test_regress_codegen_contextlib_async_decorator_shape.py`, frontend
compile-only, never applies the decorator) driven end-to-end.

## Current behaviour (measured 2026-12-10)

Refused at the frontend, falling back to source:

```
main_co: a call to unresolved callee 'd(...)' is not supported in a
compiled generator/coroutine body (not a builtin this emitter
supports, a known module-level/imported function, a same-module
struct constructor, or a declared callable-value local)
```

The refusal is the end of `_cpx_call_ident`
(`mojo/backend_gimple/cpp_core.py`, ~line 7101). `d` is a declared
local of struct-pointer type (`Dec *`); no arm of the IdentExpr-callee
dispatch resolves a call through the instance's `__call__` method.
The declared-callable-value-local arm (~line 6836) keys on the
`_CPP_CALLABLE_CTYPE` family, not on a struct pointer, and the
struct-constructor arm (`_cpp_is_struct_ctor_call`, line ~419) keys on
the callee NAME being a struct, not a local holding one.

## Acceptance

The program above, compiled and run, prints `42\n`.

## Done when

`python3 test_codegen_async_instance_dunder_call.py` — new file, not
registered in `tools/suite.py`. Reuse `_build_async_program` from
`test_regress_codegen_async_with_aenter_boxed.py`; assert exact
stdout. `test_regress_codegen_contextlib_async_decorator_shape.py`
(part 3) and `test_await_captured_callable.py` must still pass.

## Implementation notes

- The shape to reuse is the existing struct-pointer-local method call
  (`<local>.<method>(...)`) in `_cpx_call_member`
  (`gen._struct_method_names` / `_struct_method_csym`), which already
  pads defaulted trailing arguments
  (`_cpp_pad_struct_method_call_args`). In `_cpx_call_ident`, when the
  callee name is a declared local whose ctype is `<Struct> *` and the
  struct defines `__call__` (`'__call__' in
  gen._struct_method_names.get(<Struct>, ())`), emit that method call
  with the local as receiver — the same emission, through the same
  predicate, not a second one. Static/classmethod `__call__` shapes
  (no receiver slot) follow the member arm's existing receiver rules.
- `d(foo)` is the SYNC `__call__` returning the nested async `inner`;
  the following `await decorated(...)` is the captured-callable await
  landed by the part-2/3 work. If, after the `__call__` arm lands, the
  await of the returned closure refuses on a distinct shape, stop at
  the `__call__` fix, file that refusal as part 8, and do not widen
  this part.
- Keep the honest refusal for every other unresolved callee: the
  end-of-function raise stays for callees that are neither declared
  callable locals nor struct-pointer locals with a `__call__`.

## Out of scope

- Imported/foreign class construction in coroutine bodies (exit-wrapper
  part 1, decision made 2026-12-10: hand-ported Mojo std shim).
- Calling an instance whose type is only a word (no static struct).
- `__call__` returning a generator (yield-from delegation shapes).

## Status (2026-12-10)

Filed from measurement. Not started.
