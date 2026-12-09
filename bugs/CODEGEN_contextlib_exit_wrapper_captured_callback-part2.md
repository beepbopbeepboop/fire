# CODEGEN: `await <call through a callable word>` — route it through `mojo_dyn_call` packing + a generic handle awaiter (part 2 of 3)

Split out of `bugs/hard/CODEGEN_contextlib_exit_wrapper_captured_callback.md`
(SPLIT). Part 2 of 3; builds on part 1 (async functions as values) and is
built on by part 3 (the captured-callback contextlib shape).

## Goal

Make the C++20-coroutine path lower `await <call>` where the callee is a
callable WORD — a callable-valued parameter of the enclosing compiled unit,
a word local, or an unpacked call word (exactly `_cpp_dyn_call_expr`'s gate)
— instead of the honest refusal every such await hits today. The lowering:
pack the call's arguments exactly as `_cpp_dyn_call_expr` already does
(`MojoList *` / `MojoDict *`, `mojo_args_extend_word` /
`mojo_kwargs_merge_word` for `*x` / `**x`), dispatch through `mojo_dyn_call`,
and `co_await` the returned handle word through a GENERIC handle awaiter
emitted in the generated .cpp preamble (where every other `_mojoasync_*`
struct and `_MojoCppExc` live — no `runtime/` file changes;
`mojo_async_schedule_ready` already exists).

This replaces the DEAD parameter-callee fallback that
`mojo/backend_gimple/cpp_core.py:7262-7282` (landed 0a67ef22e) currently
holds: it reads `gen._cpp_param_ctype` (never assigned ANYWHERE in the tree)
and `func_param_types[fname]` (a LIST for functions; no production code
registers a per-parameter callable-ctype STRING), and even when it fires it
emits `{fname}_Awaiter` using the PARAMETER NAME as the awaiter base — a unit
named after the parameter does not exist for a runtime callable, so it would
not link. Remove that dead read; do not keep a parallel implementation.

## Measured state (2026-12-08, this tree)

All of these refuse today with the module-level
"Unsupported shape(s): <fn>: only `await asyncio.sleep(...)` ... (got
CallExpr)" (refusal raised at `cpp_core.py:7300`, recorded via
`_cpp_refusal_reasons`, raised module-wide by `_gmp_refuse_or_stub_generators`,
module_gen.py:8220):

- `async def outer(cb): y = await cb(1); return y` — direct param, fixed arg
- `async def outer(cb, *args, **kwds): await cb(*args, **kwds)` — direct
  param, star args
- `await w(...)` where `w` is a word local holding a function value (the
  exit-stack driver shape: `w = make_wrapper(); await w(a, b, c)`)

What already works (measured — the part reuses all of it):

- `mojo_dyn_call` (runtime/fire_runtime.c:4867) plain-fnptr route: calls the
  word with up to 5 int64 args, merges dict kwargs into positional order
  (fire_runtime.c:4901-4915). After part 1, a callable word IS the
  `_mojoasync_X_start` entry, so the call returns a real `MojoAsync *` frame
  handle.
- `_cpp_dyn_call_expr` (cpp_core.py:2212-2318): the whole packing machinery,
  including `*x` / `**x` spread (`mojo_args_extend_word` /
  `mojo_kwargs_merge_word`) and the callable gate (callee is an `IdentExpr`,
  declared word-or-cstr in `gen._cpp_declared`, and in
  `_cpp_param_names` / `_cpp_word_locals` / `_cpp_unpacked_call_words`).
- The per-function typed Awaiter (`_gen_cpp_async_unit`): the exact
  await_suspend/await_resume operations the generic awaiter must reproduce —
  set the callee promise's `continuation` to the caller,
  `mojo_async_schedule_ready(callee_addr)`, on resume rethrow the pending
  `_MojoCppExc` and destroy the frame.

THE SUBTLE PART (measured — name it before it is discovered late): the
emitted promise layouts are NOT uniform. A value-returning coroutine's
promise puts `int64_t result{}` FIRST (before `exc`/`exc_pending`/`started`/
`continuation`); a void coroutine's promise OMITS `result` entirely. A
type-erased awaiter reading the promise through one fixed head view therefore
misreads value coroutines (reads `exc` where the view says `result`). The
part must make the layout uniform — emit `int64_t result{}` first in EVERY
async promise (void ones leave it unused) — so one head view
(`result`, `_MojoCppExc exc`, `bool exc_pending`, `bool started`,
`std::coroutine_handle<> continuation`) is correct for all of them. The
typed awaiters keep working (a void awaiter still ignores `result`); check
the existing typed-Awaiter value reads against the new layout.

Cross-promise-type frame destroy: the per-unit `_destroy` extern does
`h.destroy()` on a TYPED handle. A generic awaiter holding only the address
must destroy the frame safely — verify what `std::coroutine_handle<>::from_address(addr).destroy()`
does across promise types on this toolchain (and the `_translate_pending_exc`
extern shows the intended exc-read operations); if a typed destroy is not
reachable from a word, that is the part's one real C++ problem to solve.

## Scope

- `mojo/backend_gimple/cpp_core.py` — `_cpx_await_expr`: for a `CallExpr`
  target whose callee passes `_cpp_dyn_call_expr`'s callable gate, emit
  `co_await <generic awaiter>{<dyn-call>}` — REUSE `_cpp_dyn_call_expr` for
  the packing (do not re-implement the spread logic). Delete the dead
  parameter-callee fallback (7262-7282) and its `_cpp_param_ctype` read.
- The .cpp preamble emission (where `_MojoScopeExit` / `_MojoCppExc` /
  `_mojoasync_SleepAwaiter` are emitted — see `_gen_cpp_async_unit` / the
  module preamble): the generic handle awaiter struct, over the uniform
  promise head view.
- `mojo/backend_gimple/cpp_async.py` — `_gen_cpp_async_unit`'s promise
  emission: uniform `int64_t result{}` first field (the layout fix above).
- Verify the async unit emitter maintains `_cpp_declared` / `_cpp_param_names`
  for the unit body (the dyn gate reads them); wire them if the
  coroutine-body path does not set them today.

## Acceptance

- `await cb(1)` (direct param holding a compiled async function passed at the
  call site), `await cb(*args, **kwds)` (star args), and `await w(...)`
  (word-local callee) compile under `MOJO_CORO=cpp` and RUN: the awaited
  callback executes, its return value is delivered to the awaiting coroutine,
  and the program's stdout matches CPython's.
- An exception raised inside the awaited callback propagates to the awaiting
  coroutine (the awaiter rethrows the pending `_MojoCppExc`), matching
  CPython.
- A callback word that is NOT a compiled-async handle must produce a runtime
  error (CPython parity: TypeError for a non-awaitable), never drive a
  garbage frame. If the handle table / registry (see the handle-table note at
  runtime/fire_runtime.c:4566) makes validation cheap, use it; an honest
  compile-time refusal for a statically-known non-awaitable callee is also
  acceptable. No silent miscompile.
- An unresolvable / non-gate callee still hits the existing honest refusal.
- Known limitation to HONESTLY document (not silently drop): `mojo_dyn_call`'s
  plain-fnptr route binds positionally and ignores extra args past the
  callee's arity, where CPython raises TypeError on arity mismatch. Arity
  fidelity is a broader dyn-call issue; this part keeps the limitation and
  says so (its test uses a callee whose arity matches).

## Out of scope

- The CAPTURED-callback case (`callback` is a free variable of the enclosing
  function/method, threaded as a nested unit's capture) — part 3. This part's
  gate covers the unit's OWN parameters and locals.
- Awaiting a member call on a field of unknown type (`await self.gen.aclose()`)
  — `bugs/hard/CODEGEN_contextlib_aexit_dynamic_await_on_async_generator.md`
  (a sibling lane). Its "dynamic await" need may be THIS part's generic
  awaiter — if that lane lands first, reuse the awaiter rather than adding a
  second one.
- `async with` lowering —
  `bugs/hard/CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit.md`.
- The stack-switch (A3, default) backend's own lowering of this shape. The
  cpp path is this doc's frame (the refusal reason is recorded by the cpp
  pre-pass); the stackswitch backend keeps its current behavior.

## Done when

`python3 test_await_callable_param.py` passes. New file
`test_await_callable_param.py` (repo root, beside test_gimple_async_runner.py):
pins `MOJO_CORO=cpp`, builds+runs a program with the three cases above
(direct fixed arg, direct star args, word-local callee; harness mirrors /
imports `test_gimple_async_runner.py`'s `_build_async_program`), asserting
stdout against the CPython-computed values (e.g. an awaited callback that
returns `x` and the program prints it). Each case passes a compiled async
function as a value — so this test REQUIRES part 1's value redirect. Cheap:
small module + async runtime link, same tier as `gimple-async-runner`.
[Registering the file in tools/suite.py is a follow-up, not part of this part.]

## Dependencies

Requires part 1 of this split (landed: `_funcptr_target` in
`mojo/backend_gimple/module_gen.py` redirects async names to `_start`,
pinned by `test_async_fn_as_value.py`):
the test passes a compiled async function as a value, which only resolves
once `_funcptr_target` redirects async names to `_start`.
Part 3 builds on this part's routing + generic awaiter.
