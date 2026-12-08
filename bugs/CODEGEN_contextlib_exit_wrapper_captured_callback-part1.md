# CODEGEN: a compiled async function used as a bare VALUE emits an undefined `_funcptr_` symbol — redirect it to its `_start` entry (part 1 of 3)

Split out of `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md`
(SPLIT). This part was DISCOVERED during the 2026-12-08 replan measurement:
the original doc's shape (`await callback(*args, **kwds)` on a captured
callable) cannot be tested or run end-to-end until a compiled async function
can flow as a VALUE at all, and that plumbing is broken today. It is a strict
prerequisite for parts 2 and 3, and for the real contextlib flow (a user's
callback reaches `async_callback(...)` as a bare-name reference).

## Goal

Make a compiled async function usable as a bare C value: when a reference to
a compiled async function's name is used as a value (passed as an argument,
returned, stored), the emitted function-pointer symbol must resolve to the
unit's `_start` entry point — the same redirect the generator path already
has — instead of to the function's bare mangled csym, which is never defined
(anywhere: an async function's only emitted bodies live in the companion
.cpp as `_mojoasync_*` units).

## Measured state (2026-12-08, this tree)

Repro (compiles to codegen, then DIES at `gcc -fgimple`):

```python
async def known_cb(x):
    return x

def apply(fn, v):
    return fn(v)

def main():
    print(apply(known_cb, 3))
```

The generated .c emits

```c
static void * _funcptr_known_cb_9f63a2 = (void *)known_cb_9f63a2;
```

and `known_cb_9f63a2` has NO definition in either the .c or the .cpp
(gcc: `'known_cb_9f63a2' undeclared here (not in a function)`; the only
async symbols emitted are `_mojoasync_known_cb_start` / `_is_done` /
`_value` / `_destroy` / `_translate_pending_exc`, in the .cpp). Measured:
`gcc -fgimple` rc=1 on this exact source.

Root cause: `_funcptr_target` (mojo/backend_gimple/module_gen.py:7094-7101)
redirects a bare csym to `<base>_start` ONLY for generators (it scans
`self._generator_api`). Compiled async functions — registered in
`_supported_async`/`_async_api` (top-level), `_nested_async_api` (nested
inside a top-level function), `_async_closure_api`/`_supported_async_closures`
(nested inside a struct method / comptime-bracket closure) — are not scanned,
so their value references fall through to the bare csym. The C++20-companion
side has the same gap: `calls_shared._callable_value_symbol`
(mojo/middle/calls_shared.py:64-118) documents that the C++20-coroutine body
"spells the address directly — against the REDIRECTED symbol", but the
redirect set is the generator one.

What already works (measured, so the part stays small): the `_start` extern
is emitted for every compiled async unit, top-level AND nested/closure
(e.g. `_mojoasync_CbWrap_make__exit_wrapper_start` for a nested unit);
the `_funcptr_` static machinery (`_funcptr_builtins_needed`,
`_emitted_funcptr_builtins`) and the extern decl of `_mojoasync_X_start`
(in the .c) are already in place; `mojo_fnptr_call_N` / `mojo_dyn_call`'s
plain-fnptr route call the word and return its int64 result — so once the
word IS `_mojoasync_X_start`, calling the value returns a real
`MojoAsync *` frame handle.

## Scope

- `mojo/backend_gimple/module_gen.py` — `_funcptr_target`: also scan the
  async registration maps (`_async_api`, `_nested_async_api`,
  `_async_closure_api`, and whatever `_supported_async` /
  `_supported_async_closures` key off) and redirect a matching csym to that
  entry's `<base>_start`. Mirror the generator arm exactly (same try/except,
  same `base` field read).
- `mojo/middle/calls_shared.py` — `_callable_value_symbol`: the `cxx=True`
  (C++20 companion) arm must answer the REDIRECTED symbol for async
  functions too, per its own docstring's "against the REDIRECTED symbol"
  rule. One answer, one place (that function's docstring is the contract).
- Nothing in `runtime/` changes.

## Acceptance

- A compiled async function used as a bare value (argument, return value,
  stored local) compiles (`gcc -fgimple` clean — no undeclared symbol),
  links, and the resulting word is a real frame handle: calling it through
  `mojo_fnptr_call_N`/`mojo_dyn_call` returns a NON-zero `MojoAsync *`
  (the `_start` entry mints the frame), and `_is_done` on it is false
  initially (the frame is suspended at `initial_suspend`, not garbage).
- The existing invariant in `test_gimple.py::test_every_funcptr_initializer_has_a_definition`
  (every `_funcptr_X = (void *)X` initializer has a definition) holds for
  async-function values too — that check is the part's regression net.
- Generator values keep working exactly as before (the redirect set grows;
  it does not change).

## Out of scope

- Any `await` lowering (parts 2 and 3). This part is pure value plumbing:
  after it, `apply(known_cb, 3)` COMPILES and the value is callable; what
  the program prints is the handle word, not a CPython-equal value — that
  equality is parts 2/3's job (awaiting the handle).
- The stack-switch (A3) backend's own async-value story.

## Done when

`python3 test_async_fn_as_value.py` passes. New file
`test_async_fn_as_value.py` (repo root): pins `MOJO_CORO=cpp`, builds+runs
the repro above (harness mirrors / imports `test_gimple_async_runner.py`'s
`_build_async_program`), asserts (a) the build succeeds (the undefined-symbol
gcc error is gone), (b) exit 0, (c) stdout is a single non-zero integer (the
handle word — NOT a CPython-string equality; CPython prints a coroutine repr,
this part only proves the value is a real frame). Cheap: one small module +
the async runtime link, same tier as `gimple-async-runner` (0.6 s / 0.04 GB
measured in tools/suite.py). Optionally extend the repro with a NESTED async
function used as a value (the `_nested_async_api` redirect arm) so the whole
redirect set is covered by the one command. [Registering the file in
tools/suite.py is a follow-up, not part of this part.]

## Dependencies

None — this is the base of the split. Parts 2 and 3 build on it (their tests
pass a compiled async function as a value). Land this first.
