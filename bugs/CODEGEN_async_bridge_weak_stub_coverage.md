# CODEGEN: the asyncio.run bridge's weak "unavailable" stubs are still emitted; only the two bridge names are gate-covered in the inline pipeline

**Area:** the mixed-backend `asyncio.run` bridge and the weak-stub machinery
around it — `fire.py` build_executable's A3 runtime gate (line ~1590),
`driver.py:288`'s link-mode A3 gate, the unknown-name stub path
(`mojo/backend_gimple/emit_stmts.py:8519` `_is_unknown_stmt`), the shim
registration gate (`gimple_codegen.py:8078`) vs its documented intent
(`mojo/middle/coro.py:12663`), and the extern preamble section's gate
(`mojo/backend_gimple/module_gen.py:31782`).
**Sibling doc:** `CODEGEN_weak_utility_stubs_interpose_libc_names.md` — the
same weak-stub interposition class on the `_util_pairs` preamble path (libc
names like `getpid`). Different emitter, different names, different fix; not
a duplicate, do not merge.

## What was fixed 2026-12-22 (context, not the work)

Gate job `asyncio-run-module-scope` was red at gate `288caa85c6`: the
link-mode build was broken there (`fire_cuda.c: cuda.h` — fixed by
`6a7703f4a`), so every `fire.py build` fell back to the INLINE pipeline
(`fire.build_executable`). In that pipeline the module-scope
`asyncio.run(main())` rewrite (`coro.py:7000`/`7007`/`7022` synthesizing
`__mojo_async_run_gen(h)` + `__mojo_gen_retval(h)`) produced a root C whose
ONLY definitions of those two names were the unknown-name path's weak
`"unavailable in compiled mode"` stubs — a weak definition satisfies the
executable's own references at static link — so the program printed
`__mojo_async_run_gen: unavailable in compiled mode...` and exited 0: a
silent wrong answer (CPython prints `3`).

Fixed by widening fire.py's A3 stack-switch runtime gate to also fire on
`__mojo_async_run_gen` / `__mojo_gen_retval`, so the real
`runtime/fire_coro_gen.c` implementations (which have an explicit
mixed-backend branch: `__mojo_async_run_gen`'s dyn-ops/scheduler drive at
fire_coro_gen.c:1303-1337, `__mojo_gen_retval`'s C++-handle read at :966)
are linked into the executable and their STRONG definitions win over the
weak stubs. Pinned by the inline pass in
`test_asyncio_run_module_scope_regress.py` (fails before the widening,
passes after, both pipelines x three cases). The gate doc
`gate-asyncio-run-module-scope.md` was deleted with that landing.

## What remains (the work)

1. **The weak stubs are still emitted, in BOTH pipelines' root C — they are
   merely out-linked, not gone.** Measured on the variadic case's link-mode
   root C (`gimple_codegen.compile_to_gimple_linked`): the stub definitions
   AND a statement-level `__mojo_async_run_gen (_t3);` call site inside
   `_toplevel` are both there, and the link-mode binary's disassembly calls
   the symbol through a dyld symbol stub. Link-mode correctness comes from
   `build/libmojostdlib.arm64.dylib` exporting both symbols STRONG
   (`nm -m`: `external`, not weak — compiled from fire_coro_gen.c into the
   dylib's unit list); dyld binds the strong dylib definition over the
   executable's own weak one. The inline binary links NO mojostdlib dylib
   (`otool -L`: libpython/libstdc++/CoreFoundation/libSystem only), so its
   correctness now rests entirely on the A3 units being linked into the
   executable. Any shape or pipeline where the weak stub ends up as the only
   definition reproduces the silent garbage.
2. **Family coverage is unproven.** The coro rewrite synthesizes a whole
   family (`__mojo_async_await_task`, `__mojo_async_await_sleep`,
   `__mojo_async_await_sock_recv`, `__mojo_async_task_schedule`,
   `__mojo_async_iscoroutine`, `__mojo_async_run_dyn_value`,
   `__mojo_gen_resume`, `__mojo_gen_value`, ... — census by grepping
   `coro.py` for `_call('__mojo_`). The gap class is a shape whose `.ci`
   carries NONE of fire.py's A3 triggers (`__mgco_`,
   `__mojo_coro_yield_i`, `__mojo_gen_throw`, plus now the two bridge
   names). Probed 2026-12-22 and all carried the old triggers (their
   stack-switch meta was non-empty, so `register()` ran and NO weak stubs
   were emitted for any family name): an `asyncio.iscoroutine(x)` program, a
   `create_task`+`await` program, and an `await b.get(41)` user-method
   program. The variadic case (`await b.__aexit__(1, 2, 3)` in a C++20-only
   lowering) was the only shape measured without them. Exact next step: for
   each family name, construct a source shape that reaches it, run
   `gimple_codegen.compile_to_gimple(src, 'x.py')`, and assert either a
   trigger string is present or no
   `__attribute__((weak))...<name>(` stub is emitted for it; every failure
   needs the gate widened (or item 3 done).
3. **The root fix, not done: make the shim registration unconditional.**
   `coro.py:12663`'s comment already states the intent — the
   await/asyncio.run shims are "registered unconditionally (cheap; a call to
   asyncio.run(<imported async fn>()) can appear in a module with no async
   def of its own...)" — but `gimple_codegen.py:8078`'s
   `if _coro_meta or gimple_gen_coro._NATIVE_FUTURE_CLASSES:` gate skips
   `register()` entirely for a C++20-only module, so the bridge names never
   enter `gen.func_return_types`, the unknown-name check
   (`emit_stmts.py:8519`) stubs them, and the extern preamble section
   (`module_gen.py:31782`, gated on `_stackswitch_coro_c_units` /
   `_native_future_bridge`) is never emitted either. Doing it properly:
   register the asyncio.run/await shim subset unconditionally, emit its
   externs, and stop the unknown-name path from stubbing names the runtime
   implements — then the hazard is gone instead of out-linked, and
   `fire.py`'s `closure_has_stub_definition` (bootstrap's
   `reject=CLOSURE_INCOMPLETE`) stops seeing stub text in closures that
   contain these shapes. Verification owed: stdlib compile (the `U`
   unexpected-failure count must not increase) + the asyncio job + a
   `--dump-full` closure census.
4. **The two A3 gates have diverged.** `driver.py:288` (link mode) triggers
   on `__mgco_`/`__mojo_coro_yield_i`/`__mojo_future_`/`__mojo_event_`/
   `__mojo_gen_throw`; fire.py's (inline) triggers are that minus
   future/event plus (since this landing) the two bridge names. Link mode
   does not NEED the bridge names today (item 1: the dylib's strong exports
   cover it), but a stale-CAS-dylib or a unit-list change would make link
   mode silent-garbage the same way. Next step: harmonize (or document the
   dylib-export dependency at both gates).

## Evidence log (2026-12-22, all measured on this tree)

- Pre-fix inline build of the variadic case: stdout
  `'__mojo_async_run_gen: unavailable in compiled mode__mojo_gen_retval:
  unavailable in compiled mode'`, exit 0; `nm -m` on the binary: both
  symbols `weak external`; the build scratch held no `fire_coro_gen.o`.
- Post-fix: stdout `3` (== CPython); test
  `test_asyncio_run_module_scope_regress.py` 6/6 PASS (3 cases x linked +
  inline), suite job `asyncio-run-module-scope` PASS (33 s, 0.4 GB peak).
- `.ci` trigger census (`compile_to_gimple`): variadic case — old triggers
  NONE, bridge names present; `plain_main`, `awaited_coroutine_in_main`,
  iscoroutine/create_task/await-method shapes — all three old triggers
  present, zero weak stubs for any `__mojo_*` name.
- Link-mode root C (`compile_to_gimple_linked`): bridge stubs + a
  statement-level call site in `_toplevel`; link binary `_toplevel` calls
  through `symbol stub for: ___mojo_async_run_gen`; `otool -L` shows
  `@rpath/libmojostdlib.arm64.dylib`; that dylib exports both symbols
  `external` (strong).