SPLIT: CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part1 landed (await of a compiled async method on an instance; fixed 2026-12-08, test_regress_codegen_async_aexit_vararg_call.py, doc deleted), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part2 landed (doc deleted with a41829c4f), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part3 landed (doc deleted with a41829c4f; its test is frontend-compile-only, see part4), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part4 landed (async-method `self` receiver typing at plain-method calls; fixed 2026-12-10, test_codegen_async_method_self_call.py, doc deleted), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part5 landed (vararg `__aexit__` through the async-with protocol emission; fixed 2026-12-10, test_codegen_async_with_vararg_aexit.py, doc deleted), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part6 landed (exception arguments to directly-called async methods boxed at the impl call site; fixed 2026-12-10, test_codegen_async_method_exc_args.py, doc deleted), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part7 landed (struct instance called through `__call__` in a coroutine body == `.__call__(...)` spelling, emission + closure-word assignment typing + static typing; fixed 2026-12-10, test_codegen_async_instance_dunder_call.py, doc deleted), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part8 landed (variadic capturing async closure word is a MojoVarargFn wrap of the existing trampoline, `_variadic_param_shape` shared by emission/reference/extern sites; fixed 2026-12-10, test_codegen_async_variadic_closure_call.py, doc deleted), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part9 landed (`return` inside `async with` runs `__aexit__` before delivering its value — stash+goto rewrite of body `co_return`s in `_cpw_async_with`, body block-wrapped when it carries a return, break/continue leaving the body refused via an awaiting-finally region; fixed 2026-12-10, test_codegen_async_with_return_runs_aexit.py, doc deleted), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part10 landed (inherited closure-returning method called on a subclass instance inside a coroutine body — the real AsyncContextDecorator hierarchy: `_build_closure_returning_methods` now registers inherited keys when the subclass MRO resolves to the declaring body, nested-async closure registration is per-receiver-class (ids popped only after every struct's turn, mirroring generator methods), and struct-pointer captures seed the cpp preamble typedef set; fixed 2026-12-13, test_codegen_async_inherited_closure_factory_call.py), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part11 landed (calls through module-global callable words inside compiled coroutine bodies dispatch via mojo_dyn_call under a whole-module provenance proof — `_build_global_callable_names`, post-merge union for imported bases; chained `Dec()(x)` instance application no longer stubs to 0; dot-qualified `__aenter__` lookup for statically-typed managers; word alias for disagreeing __aenter__ dispatch arms; fixed 2026-12-13, test_codegen_async_inherited_closure_factory_call.py), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part12 landed (AsyncContextDecorator/asynccontextmanager ported into runtime/host_shims/contextlib.mojo — imported form builds+runs via fire.py build matching CPython; grafted nested-async registration accepts imported declaring structs; fixed 2026-12-13, test_codegen_async_inherited_closure_factory_call.py), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part13 landed (async-with exception path: body exceptions staged into __aexit__(typ,value,tb) with suppression semantics — agen athrow now resumes the generator body (except suppresses, finally runs, mismatch propagates); athrow tag recovered from the protocol typ companion; fixed 2026-12-13, test_codegen_async_inherited_closure_factory_call.py), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part14 landed (whole-file g++ clean: nested-sync own-body return scan + helper param word-unify/call-arg cast + stmt-arm nested-helper exclusion, exc-attribute reads on handler vars lower to the None word, word-typed raise cast, void-__aexit__ suppress cast, agen-start bare-ctype registration; fixed 2026-12-13, test_codegen_async_inherited_closure_factory_call.py), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part15 landed (dyn-constructed sync-generator handles resume through the ordinary with protocol (runtime mojo_dyn_cm_enter/exit_* tag dispatch + word-manager arm), return-through-with evaluates its value before __exit__ (emit-frame with-ret handling), sync ContextDecorator/contextmanager ported to the shim, sync with inside async bodies via dyn-cm dispatch; fixed 2026-12-13, test_codegen_async_inherited_closure_factory_call.py), CODEGEN_contextlib_inner_async_with_requires_compiled_aenter_aexit-part16 landed (sync-generator throw lands at the yield for typed, field-held and shim handles (gensig stage+resume for C++20 generators, dyn peek helper for word handles, sent-await noexcept removed), throw link detection widened in fire.py/driver.py/test harnesses; fixed 2026-12-13, test_codegen_async_inherited_closure_factory_call.py)
# CODEGEN: contextlib inner() / AsyncContextDecorator.__call__ — `async with` requires compiled async __aenter__/__aexit__
\n## Blockers (measured 2026-12-07)\n\n`Lib/contextlib.py`'s `AsyncContextDecorator.__call__(self, func)` (line ~99):\n\n```python\nclass AsyncContextDecorator:\n    def _recreate_cm(self):\n        return self\n\n    def __call__(self, func):\n        @wraps(func)\n        async def inner(*args, **kwds):\n            async with self._recreate_cm():\n                return await func(*args, **kwds)\n        return inner\n```\n\nThe generated `inner` is an `async def`, so codegen treats it as a compiled coroutine function and refuses to emit it because:\n\n```\nUnsupported shape(s): inner: `async with` requires compiled async __aenter__/__aexit__ methods.\n```\n\nThis happens at compile time when `_gen_cpp_async_unit` processes the body of `inner`: it sees `async with self._recreate_cm():` and needs to lower the protocol (`co_await __aenter__`, bind result, run body, then `co_await __aexit__`). The machinery in `_cpw_async_with` (in cpp_async.py) looks up the manager's `__aenter__`/`__aexit__` methods via `_async_api`/`_async_gen_api` maps keyed by method name. For `self._recreate_cm()` (an ordinary instance method), there is no entry in those maps yet — they only contain entries for *compiled* async methods defined earlier in the module.\n\n## Root cause\n\n`_gen_cpp_async_unit` builds per-method API maps from `_async_api`, `_async_gen_api`, `_generator_api`, etc., but these maps are populated during gen_module's pre-pass loop over modules in source order. A method like `self._recreate_cm` is discovered later than its own definition... actually here it's defined before `inner`? Let me check: `_recreate_cm` is on `_GeneratorContextManagerBase` (defined earlier) and on `_AsyncGeneratorContextManager` (later). The map lookup uses the enclosing scope side channel (`_cpp_async_enclosing_scope`), which for `inner` points to the enclosing top-level function's name rather than `self._recreate_cm`. So when lowering `inner`, the code finds `__aenter__ = cls.__aenter__` → `Ctx.__aenter__` (not found in maps) → falls through to \"only await sleep/sock_recv/call-to-compiled-async\" refusal.\n\nThe fixpoint mentioned in the 2026-11-19 entry was already landed: names grow monotonically, so iterating until all methods have their async counterparts resolves this. But the current state still shows the refusal for `inner` — meaning either the fixpoint didn't fully propagate or the specific case of `self._recreate_cm()` isn't covered.\n\n## What's needed\n\nSupport **`async with`** inside a compiled async coroutine body where the manager's `__aenter__`/`__aexit__` are ordinary methods (not compiled async functions). The runtime already has `mojo_dyn_call` for calling callable values; we need a corresponding mechanism to drive an arbitrary awaitable value (the generator handle returned by `func(*args, **kwds)`) via Step A's scheduler.\n\n## Related files\n- `mojo/backend_gimple/cpp_async.py` — `_gen_cpp_async_unit` (coroutine frame emission)\n- `runtime/fire_runtime.c` — `mojo_dyn_call(int64_t fn, MojoList *args, MojoDict *kw)`\n\n## Status (2026-10-29 — trigger not yet isolated; regression test withdrawn)\n\nThe earlier 2026-10-29 entry's `test_contextlib_async_regression.py` was a tautology (built the refusal string itself and asserted substrings of that literal, so it could never fail and proved nothing about the compiler). It is deleted. Nothing in this session changed `mojo/backend_gimple`.\n\n## Next step (exact, in order)\n\n0. Minimal reproducer for the arity defect above is `Box` with `async def __aexit__(self, *exc_details)` called as `await b.__aexit__(1, 2, 3)`.\n1. Find the minimal refused shape through the `module_gen.py` path: call the module generator directly on a copy of `Lib/contextlib.py` reduced one function at a time, bisect until the refusal message is produced by one function. Record the minimal source.\n2. Only then write the regression test: calls that same entry point on that minimal source asserts the refusal is ABSENT. Must fail before the fix.\n3. Fix itself is the two `cpp_async.py` extensions described in the bug doc.\n\n## Verification\n\nOnce fixed, this minimal source should compile:\n\n```python\nclass Ctx:\n    async def __aenter__(self):\n        return self\n    async def __aexit__(self, *exc_info):\n        pass\n\nasync def inner(cb, *args, **kwds):\n    await cb(*args, **kwds)\n```\n\nwhich now compiles after the parameter-callee fallback.

## Status (2026-12-13 — part10 landed; part11 named: module-global callable words)

Part10 (this round) landed the faithful same-module hierarchy end to end:
`AsyncContextDecorator`-shaped base defining `_recreate_cm`/`__call__`
(`async with self._recreate_cm(): return await func(*args, **kwds)`),
subclass defining only `__aenter__`/`__aexit__`, applied as `d(foo)` or
`d.__call__(foo)` inside a coroutine body. Three stacked defects, each
measured by bisecting that shape down:

1. Assignment typing: `_closure_returning_methods` was keyed by declaring
   struct only, so `(Sub, __call__)` missed (infra_infer expansion to
   inherited keys, MRO-first-definer semantics, override guard tested).
2. Grafted-body emission: nested-async registration popped `id(inner)`
   after the defining struct, so `Sub_make`'s body read `inner` as
   `(int64_t)0 /* ct param or undeclared */` and segfaulted in
   `mojo_dyn_call` (module_gen per-receiver-class registration).
3. Preamble typedefs: the captured `self: AsyncDec *` never seeded
   `_cpp_param_struct_names`, so g++ rejected the unit
   ("'AsyncDec' does not name a type") (cpp_async capture seeding).

Regression: `test_codegen_async_inherited_closure_factory_call.py`
(18 checks, build-and-run vs CPython-derived stdout), neighbours and
`tools/suite.py stdlib` green on this tree.

**Remainder (part11), measured 2026-12-13** — calling a MODULE-GLOBAL
callable word inside a compiled coroutine body is refused in both
spellings, same-module included (minimal reproducers, compile-only via
`gimple_codegen.compile_to_gimple_with_cpp`):

- sync factory global: `g = make()` (`make` returns a plain nested
  `def`), `v = g(41)` in `async def main_co` →
  `a call to unresolved callee 'g(...)' is not supported ...`.
- async factory global: `make` returns a nested `async def inner`;
  `await g(41)` → `only await ... is supported (got CallExpr)`;
  local rebind `gg = g; await gg(41)` fails identically (the assignment
  from the global is not word-typed).
- manager spelling: `async with managed(21):` where `managed` is a
  module-global helper (the `@asynccontextmanager` shape) → unresolved
  callee `'managed(...)'`. This is the remaining blocker for the
  single-module whole-`Lib/contextlib.py` usage program
  (`@asynccontextmanager` + subclass-decorated `foo` awaited in
  `main_co`), which still refuses at `managed(...)`.
- The `fire.py build` (do_imports=True) form refuses earlier at
  `await foo(...)` for an imported-`AsyncContextDecorator` subclass —
  re-measure after the same-module arm lands; it may additionally need
  cross-module `_async_closure_api` visibility for the imported `inner`.

Part11 plan: teach the coroutine-body call arms
(`mojo/backend_gimple/cpp_core.py` `_cpx_call_ident` family and the
assignment-typing consumer of `_cpp_method_call_returns_closure`) that
an `IdentExpr` callee bound as a module-global callable word (read via
the module-globals mirror) dispatches through `mojo_dyn_call` like a
word local, and type locals assigned from such a global as word locals;
the `await` validation in `cpp_async.py` must accept the same spelling.
Proving tests: build-and-run the four minimal shapes above plus the
single-module real-`contextlib.py` usage program, stdout vs CPython.

## Status (2026-12-13 — part11 landed; remainder named)

Part11 landed the module-global callable-word shapes end to end
(build-and-run, stdout vs CPython): direct sync call `g(41)`, direct
`await g(41)`, local rebind `gg = g; await gg(41)`, `async with
managed(21)` over a global helper, and a module-level `@Dec()`-decorated
async fn awaited by bare name. Layers, each bisected:

1. Admission/provenance: `_build_global_callable_names` (infra_infer)
   proves a global callable only when EVERY top-level binding is
   closure-returning (factory call, lambda, proven alias, decorated def
   incl. the desugared `name = Dec()(name__undecorated)` application;
   factory proof widened for the desugared inner-decorator shape
   `helper = wraps(func)(helper__undecorated)` inside
   `asynccontextmanager`). `_cpp_callee_is_dynamic_word` admits it;
   `_cpp_dyn_call_expr` reads it through the globals mirror; locals
   rebound from it are word-typed. A proven-int global still refuses
   (guard-tested). A post-merge union in module_gen covers decorator
   bases inherited from imported structs.
2. Chained instance application: ordinary-path `Dec()(x)` stubbed to
   `(int64_t)0 /* indirect call via CallExpr */` (the desugared
   `@Dec()` application at module init stored 0 into `foo`, segfaulting
   the dyn await). `_lc_non_ident_callee` now rewrites it to
   `Dec().__call__(x)` (incl. inherited-`__call__` via post-merge
   `_struct_method_names`).
3. Async-with on such managers: the statically-typed path never tried
   the dot-qualified registration key (`Struct.__aenter__`), and the
   dispatch table refused `as` aliases when `__aenter__` overrides
   return different types (contextlib has five). Both fixed: dot key
   in candidates; word alias with per-arm casts (double-result mixes
   still refuse honestly).

Verification: regression file 35/35 (incl. compile-only whole
`Lib/contextlib.py` + usage single-module, which now compiles);
neighbour part tests green; `tools/suite.py stdlib` PASS.

**Remainder (part12), measured 2026-12-13:**

- Imported form (`fire.py build`, `from contextlib import
  AsyncContextDecorator`): the compiled path resolves `contextlib` to
  `runtime/host_shims/contextlib.mojo`, which deliberately omits
  `AsyncContextDecorator`/`asynccontextmanager` (its docstring, lines
  66–72: decorator shapes were separate compiler work). The subclass
  therefore has no inherited `__call__` at all in that TU — the blocker
  is shim coverage, not `_async_closure_api` visibility (the same-module
  shapes prove the dyn-await machinery crosses fine once the class
  exists). Part12: port `AsyncContextDecorator` (+ `_recreate_cm` /
  `__call__` / nested `inner` verbatim) and `asynccontextmanager` with
  its `_AsyncGeneratorContextManager` into the shim, then re-prove the
  imported DEC_ONLY/managed programs build+run. The shim's formal
  counterpart (`formal/hostmods/contextlib.mojo`) is a separate file
  and stays as is.
- Whole-`Lib/contextlib.py` runtime build (single-module) still fails
  g++ in unrelated units — `AsyncExitStack.__aexit__` calling nested
  sync `_fix_exception_context` from an async body, and
  `exc.__cause__` typing in `_AsyncGeneratorContextManager.__aexit__`.
  Measured identical on the pre-part10 tree (cf4aa5a36) via a baseline
  worktree, plus one further error part10 already fixed; pre-existing,
  not part11 regressions. The compile-only verdict above is the bar
  until those units get their own parts.

## Status (2026-12-13 — part12 landed; part13 named: agen athrow resumption)

Part12 landed the imported form end to end. `runtime/host_shims/
contextlib.mojo` now carries `_GeneratorContextManagerBase`,
`_AsyncGeneratorContextManager`, `AsyncContextDecorator` and
`asynccontextmanager` (subset `__aexit__`: no
`__traceback__`/`__cause__`/`__context__` branches, no `@wraps`, no
instance `__doc__` — each documented in the shim). A `fire.py build`
program doing `from contextlib import asynccontextmanager,
AsyncContextDecorator`, `@asynccontextmanager` + `@Dec()` usage, builds
and runs byte-identical to CPython (`enter 21/value 42/exit 21/dec
enter/foo 20 22/dec exit/result 42`), also through the link-mode
replica in the regression test (41 checks green; neighbours and
`tools/suite.py stdlib` PASS). Two compiler fixes rerooted here:

- The global-callable builder now takes imported factory defs
  (post-merge union) and unwraps cast-wrapped decorator applications,
  so an imported `asynccontextmanager` proves the user's `managed`.
- Nested-async registration accepts GRAFTED methods whose declaring
  struct is imported (their inner nodes were never collected into the
  prog gen's `_async_fns`): without it the prog TU's grafted
  `Dec___call__` read `inner` as a literal 0 and segfaulted in
  `mojo_dyn_call` — the cross-module twin of part10 layer 2.

**Remainder (part13), measured 2026-12-13 — agen `athrow` never resumes
the generator body.** Identical same-module and imported (so not a shim
or part11/12 regression): an exception raised in an `async with` body
over `@asynccontextmanager` is not thrown into the async generator;
`await self.gen.athrow(value)` re-raises the staged exception without
entering the body, so neither the generator's `except` clause
(ValueError-specific or BaseException) nor its `finally` runs, and
suppression-via-generator-handling never happens. Reproducers (both
same-module with the shim port classes inlined, both build+run):

- `except ValueError: print("gen caught")` around the yield; body
  raises ValueError → compiled prints `outer caught`, CPython prints
  `gen caught` and suppresses.
- `finally: print("gen cleanup")` around the yield; body raises →
  compiled skips the finally entirely, CPython runs it before
  `outer caught`.

Fix locus: the agen throw path (`mojo_agen_athrow` / `{base}_vt_arm_throw`
in cpp_async.py + runtime staging in fire_async_runtime) must resume
the suspended frame with the staged exception raised at the yield
point, so body handlers/finally execute and a caught-and-returned
throw surfaces as StopAsyncIteration to `__aexit__`. Proving tests:
the two shapes above vs CPython, same-module and imported.

Also still open from part11's Status (unchanged, pre-existing on the
pre-part10 tree, measured by baseline worktree): whole-single-module
`Lib/contextlib.py` runtime g++ failures in `AsyncExitStack.__aexit__`
(nested sync `_fix_exception_context` called from an async body —
`'_fix_exception_context' was not declared in this scope`, int64→char*
throw) and `_AsyncGeneratorContextManager.__aexit__` (`exc.__cause__`
on a char*-typed except binding). Those are separate units/shapes from
part13's resumption defect; the shim's flat `AsyncExitStack` already
avoids the first by construction.

## Status (2026-12-13 — part14 landed (items 1–3); part15 named: sync twins)

Gate-by-gate on the part14 list:

1. **Trailing try/finally after multi-except — correction: not a
   defect.** The round-4 divergence was measured on a probe subset of
   `__aexit__` that omitted the trailing try; minimal reproducers
   (try/except then try/finally at top level, inside `else`, with
   three excepts) all preserve it, and the real shim `__aexit__`
   (trailing try included) matches CPython on yield-from-handler:
   `RuntimeError("generator didn't stop after athrow()")` escapes,
   exit 1. Pinned (`test_imported_yield_from_handler_raises_runtime_error`).
2. **Whole-file g++ — FIXED.** The single-module `Lib/contextlib.py`
   `.cpp` now passes g++ syntax and links (pinned
   `test_whole_contextlib_cpp_passes_gxx`). Landed shapes:
   nested-sync helpers in async units (own-body return scan — the
   `_walk_ast` void-return checks counted nested returns; helper
   param word-unification `char*`/`int64_t` with call-site word-pack
   casts; the statement captured-callable arm no longer preempts
   registered nested helpers); exception-attribute reads on
   handler-bound vars (`__cause__`/`__context__`/`__traceback__` →
   None word in emission and both typing estimators, where a message
   word previously emitted invalid `exc.__cause__` on `char*`);
   word-typed `raise <var>` casts to `char*`; void-returning
   `__aexit__` units await for effect instead of casting void to
   int64 in the suppress slot. Runtime of the whole file in
   `do_imports=False` mode still stops at the unresolved
   `functools.wraps` stub (`wraps: unavailable in compiled mode`) —
   that mode never inlines functools; the imported (shim) form is
   the supported runtime path and is byte-identical above.

## Status (2026-12-13 — part16 landed (sync throw); part17 named)

Part16 landed throw-into-sync-generator resumption, same-module and
imported, build+run vs CPython:

- **Typed handles (`g.throw(...)`):** `_lower_generator_throw` used the
  A3 stack-switch `__mojo_gen_throw` for every generator, including
  C++20-compiled ones — wrong runtime for the frame (crash) and a link
  failure wherever fire_coro_gen.c was not linked. C++20 generators now
  stage via `mojo_gen_throw_set` + `{base}_resume` (the yield
  await_resume throws the staged exc into the body, mirroring the agen
  arm); A3 generators keep `__mojo_gen_throw`. Link detection widened
  with the `__mojo_gen_throw` marker in fire.py, driver.py and both
  test harnesses. The sync generator's sent awaiter also lost its
  `noexcept` — throwing from it terminated the process instead of
  landing in the body's handlers.
- **Field-held handles (`self.gen.throw(value)`):** word receivers now
  route to `mojo_dyn_gen_throw` (gensig peek → stage → resume → boxed
  value; unregistered handles raise AttributeError, never a silent
  no-op). Suppression, finally, and mismatch propagation all match
  CPython, same-module and through the shim twins (pinned).

Verification: regression file 83 checks green; generator
throw/send/close subset of test_gimple_generator_runner PASS;
neighbours green; `tools/suite.py stdlib` PASS (one RESOURCE-capped
attempt under contention, clean pass on retry).

**Remainder (part17), measured 2026-12-13:**

- Plain `with CM():` in `main()` (direct struct manager, ordinary
  path) hangs — verified identical at baseline 55125e911 by temp
  worktree, pre-existing and unrelated to parts 10–16 (the dyn and
  decorator shapes all run). Locus not yet isolated (ordinary
  with-exit emission for a plain struct manager in the entry-point
  function); reproducer is the R2 minimal in the round-6 notes.
- Field-held A3 (stack-switch) handles: dyn throw refuses
  (AttributeError) where a gensig handle is required; typed A3 throw
  works. Narrower than the above; only matters for handles stored in
  fields across the A3/cpp boundary.
- `functools.wraps` in `do_imports=False` single-module mode remains
  an unresolved stub by that mode's definition (no import inlining);
  dispositioned as accepted: the supported runtime path for real
  contextlib usage is the imported shim form, byte-identical above.
3. **Parameterized agen-start crash — FIXED.** Ordinary-code
   `agen(7)` crashed the compiler (`'tuple' object has no attribute
   'strip'`): async-gen registration stored `(name, ctype)` pairs in
   `func_param_types[f"{base}_start"]`, which `_emit_call` reads as
   bare ctype strings. Both registration sites now store bare ctypes
   (api `params` keeps pairs). Pinned build+run from `__init__`.
4. **Sync twins — NOT ported (part15).** Verbatim sync port measured
   broken same-module: a sync generator function passed as a callable
   word through a closure env and constructed via `func(*args, **kwds)`
   in `__init__` yields a handle `next()` does not resume (setup/finally
   never run; the unadvanced handle word is returned as the value),
   while direct constructions (named generator, base-class indirection)
   all work. Locus: ordinary-path dyn-call construction of a sync
   generator (`mojo_dyn_call` → `_gen_sig_call` handle registration vs
   `mojo_next_word`'s `_gen_handle_peek`, runtime/fire_runtime.c) and/or
   the untyped field typing of `self.gen`. Reproducers (same-module,
   build+run): `contextmanager` helper → `_GeneratorContextManager(func,
   args, kwds)` → `with managed(21) as v` prints garbage pointer and
   never enters; helper pre-calling `func(*args, **kwds)` identical.
   Part15: fix that handle path, then port `ContextDecorator` /
   `contextmanager` / `_GeneratorContextManager` into the shim
   (subset `__exit__` mirroring the async twin's documented omissions)
   with imported-form pins (sync `with` in sync fn; sync `with` inside
   an async body currently refuses separately —
   "`with` inside an async function body is only supported for a
   recognized no-op guard type" — that arm is part15 scope too).

Verification: regression file 68 checks green (56 prior + part14
cases); neighbours green; `tools/suite.py stdlib` PASS.
(Recovery note: this round's first attempt was interrupted by a lane
switch to a20c-6; the edits above were intact in this worktree and
are committed here unchanged.)

## Status (2026-12-13 — part15 landed (sync twins); part16 named: sync gen throw)

Part15 landed the sync twins end to end on their normal paths.
Measured root causes, gate by gate:

1. **Dyn-constructed sync-generator handle (the part15 item-1 locus,
   corrected):** registration and `mojo_next_word` peek were sound;
   the actual defect was dispatch. An ordinary `with` on a word-typed
   manager (dyn-call result) never called `__enter__` at all — it
   bound the raw word (`/* with: __enter__ (int64_t) */` placeholder).
   The ordinary with lowering now has a word-manager arm driving the
   runtime's new `mojo_dyn_cm_enter` / `mojo_dyn_cm_exit_normal` /
   `mojo_dyn_cm_exit_exc` (fire_runtime.c + header decls + rt_sigs):
   registered generator handles delegate to the gen-cm helpers;
   struct managers dispatch by instance getattr (bound method — the
   class table files no `__enter__`/`__exit__` slots, and its raw
   unbound functions must not be called without `self`). Handles
   constructed via `func(*args, **kwds)` through shallow/deep closure
   envs, pre-called in helpers, and direct constructions all resume
   correctly now (setup/finally run, values exact).
2. **Return-through-`with` ordering:** the statement-level interceptor
   emitted `__exit__` before the return expression evaluated
   (`with cm: return f()` ran exit first). Returns now route through
   the emit-frame's with-ret arm (value already lowered → stash → pop
   → teardown → deferred return), mirroring the try frame; the
   statement-level pre-emission is removed. `Dec.__call__`'s inner now
   prints `dec enter / foo 20 22 / dec exit / result 42` exactly.
   (A plain `with CM():` in `main()` still hangs at baseline
   55125e911 — pre-existing, unrelated shape, verified by baseline
   worktree; not this round's regression.)
3. **Sync twins ported:** `ContextDecorator`, `contextmanager`,
   `_GeneratorContextManager` (subset `__exit__` mirroring the async
   twin) in the shim, with imported-form pins: sync `with` in sync
   code, decorator application, and sync `with` inside an async body
   (new `_cpw_sync_with` arm: dyn-cm enter/exit, try/catch staging to
   `mojo_dyn_cm_exit_exc`'s suppress/propagate/new-exc three-way
   result, returns via the awaiting-finally region).

Verification: regression file 74 checks green; neighbours green;
`tools/suite.py stdlib` PASS (one RESOURCE-capped attempt at the
4 GB ceiling under contention, clean pass on retry).

**Remainder (part16), measured 2026-12-13:**

- **Throwing into a sync generator does not land in its body.**
  `self.gen.throw(value)` in the shim `__exit__` (field-held handle,
  dyn path) never enters the generator's `except`/`finally` around
  the yield — the trailing `RuntimeError("generator didn't stop
  after throw()")` fires instead of suppression (same-module and
  imported reproducers in the test file's part16 note). The direct
  typed-handle spelling (`g.throw(...)` on a `MojoGenerator *` local)
  additionally fails to link in the ordinary harness
  (`__mojo_gen_throw` defined in fire_coro_gen.c, which that harness
  does not link — a header declaration now exists so the call at
  least compiles where the file is linked). Locus: sync-generator
  throw staging/resumption for dyn/field-held handles
  (`_gen_handle_peek`-keyed throw state + step await_resume throw,
  runtime/fire_runtime.c + emit_calls throw arms), mirroring what
  part13 did for async generators.
- Whole-file single-module runtime still stops at the unresolved
  `functools.wraps` stub in `do_imports=False` mode (unchanged from
  part14; the imported shim form is the supported runtime path).

## Status (2026-12-13 — part13 landed; part14 named)

Part13 landed the async-with exception path. Root cause was
consumer-side, not in the agen arms (which already staged and threw
correctly): `_cpw_async_with` emitted `__aexit__(0,0,0)` only on the
fallthrough path, so a body exception bypassed `__aexit__` entirely
(its own comment admitted "Exceptions in body not fully propagated").
The body + return tail now run inside a try whose catch stages the
`_MojoCppExc`, calls `__aexit__(type_id, msg-word, 0)`, suppresses on a
truthy result and rethrows otherwise; an `__aexit__` that itself raised
on the return path is marked and propagates without a second call.
Tag preservation: `athrow(value)` inside `__aexit__(typ, value, tb)`
injects the sibling `typ` parameter's tag (`_cpp_athrow_exc_parts`
companion lookup; `_gen_cpp_async_unit` now records
`_cpp_current_fn_node` like the generator builder) — without it the
injected tag-0 leniently matched the consumer's first handler and
suppression inverted. Verified same-module and imported, build+run vs
CPython: generator `except ValueError` suppresses; `finally` runs and
mismatched TypeError propagates through the ValueError-only handler.
Regression file 56 checks green; neighbours green (one pin in
test_regress_codegen_async_with_untyped_manager_dispatch updated: the
dispatch table now emits per-class arms on both exit paths, asserted as
a distinct-tag set); `tools/suite.py stdlib` PASS.

**Remainder (part14), measured 2026-12-13:**

1. Yield-from-handler after `athrow`: when the generator catches the
   thrown exception and yields again, CPython's `__aexit__` falls
   through to `raise RuntimeError("generator didn't stop after
   athrow()")` in a trailing try/finally — that trailing try is
   DROPPED in lowering when it follows a multi-except try in the same
   async-unit block (generated `__aexit__` else-branch ends after the
   catch dispatch; measured on the CM shape above vs CPython, which
   raises RuntimeError out of the async-with). Locus: async-unit
   try-statement lowering for a try/except immediately followed by a
   try/finally statement in the same block (cpp_core `_cpp_try_stmt`
   region sequencing).
2. Whole-file single-module runtime g++ failures (unchanged from
   part11 Status, pre-existing on pre-part10 tree):
   `AsyncExitStack.__aexit__` nested sync `_fix_exception_context`
   called from an async body, and `exc.__cause__` on a char*-typed
   except binding in `_AsyncGeneratorContextManager.__aexit__`.
3. Parameterized agen start call from `__init__`
   (`self.gen = agen(7)`): compiler crash `AttributeError: 'tuple'
   object has no attribute 'strip'` in `_emit_call` arg-pair handling
   (emit_resolve) — zero-arg agen starts work; the aexit-asyncgen
   shapes use those. Found while probing part13; locus
   `_emit_async_generator_start_call` arg_pairs vs `_emit_call`
   expectations for typed params.
4. Sync twins still absent from the shim (`ContextDecorator`,
   `contextmanager`) — unchanged from part12's scoping note.\n