## 2026-12-15 (a20n490 census, commit-before-code) — base ba5195e9f measured; both remainders reproduce verbatim both backends

Base: `ba5195e9f` on
`work/a20n490-compile-fail-lib-contextlib-re` (worktree
`a20-a20n490-compile-fail-lib-contextlib-re`), host python3 3.15.2.
Ancestry verified by `git merge-base --is-ancestor` (all yes on
this base): a20n483 Option B `e5b88e463`, pin flip `c182da557`,
and their landing `ba5195e9f`. Children of `ba5195e9f` have no
fix for either remainder below yet.

Reproduced verbatim on this base (`fire.py build` + run,
memslot gb16; parking shape = the pin file's
`test_cross_scheduler_parking_stays_loud` src):

| shape | stack-switch | cpp |
|---|---|---|
| PARKING (pin shape) | RUN rc1 `Unhandled exception: No module named '_warnings'` (exe `drive_once`/`__mojo_async_run_until_complete` → dylib `mojo_raise` +788) | BUILD rc1 refusal by name: `Unsupported shape(s): main_async: only await asyncio.sleep... or await <call to another compiled async function...> (got CallExpr)` via `module_gen._gmp_refuse_or_stub_generators:10935` |
| CONTROL (trivial `asyncio.run` printing 7) | RUN `7\n` rc0 | RUN `7\n` rc0 |
| METHOD_CLOSURE (pin `Deco()(work)`, `await inner(41)`) | RUN rc1 `No module named '_warnings'` (same stack) | BUILD rc1 same `main_async ... got CallExpr` refusal |

So remainder (1) is a runtime/closure artifact reachable only on
the SS shapes that enter a cpp nested closure (control proves
asyncio itself fine), and remainder (2) is one generation
eligibility locus shared by PARKING and METHOD_CLOSURE under
cpp: `main_async`'s `await inner(fut)` / `await inner(41)` where
`inner` is bound from `Deco()(work)` — a method-factory call
result, not a bare def / call-bound / await-bound provenance the
cpp pre-filter admits. Pin census claim from a20n483 (run again
by this lane before any fix): pin file 36 pass / 4 baseline
fails (`_warnings` SS method, cpp refusal method ×2, parking SS
`_warnings`) must not grow; `test_gimple.py` 529/0 fresh-delta.

Fix order for this lane, locus-by-locus with pins: (1) close the
`_warnings` closure gap so the flipped SS parking pin (`7`) and
the method-closure SS shape run (discriminant: pristine
baseline disposable worktree, removed after, per a20n483);
(2) cpp eligibility for the method-factory-bound `inner` in
`main_async` (generation refusal above); (3) round-6 shapes
(cross-sleep / cross-task / cancel-parked) only if measured to
demand it after (1)+(2). Full close = parking pin green on BOTH
backends (`7` == CPython) with the 4 baseline fails gone, not
merely not-grown, then delete this doc + ratchet zero-NEW.

## 2026-12-15 (a20n483 round) — (1) Option B step 1 LANDED (shared MojoSchedState, mechanism proven two-copy with baseline negative control); parking pin flipped to `7` but stays red HERE pre-boundary on the `_warnings` closure artifact (discriminated precisely, both closures); full-file LINK CLOSED both modes — doc stays open for the `_warnings` gap + cpp generation locus only

Commits: census `73ad6d11c`, Option B `e5b88e463`, pin flip
`c182da557`. Base `f1578972a` (a20n468 loci `1048e5656`/`e4359d1ea`
verified ancestors, census section below).

### (1) Cross-scheduler parking — Option B step 1 landed; asyncio-level proof blocked pre-boundary by `_warnings`

**The merge (chosen reading: round-6 Option B, step 1).**
`runtime/fire_async_sched.c`'s private statics (ready queue,
timers, reactor regs + kq/epoll fd, `g_futwaits`,
`g_tasks`/`g_taskwaits`) are hoisted into one `MojoSchedState`
published by `__mojo_sched_state_publish` and resolved init-once
via `dlsym(RTLD_DEFAULT)` (the dyn-registry convergence precedent),
copy-local zero-initialised fallback for standalone links. The
`g_*` names survive as macros onto the state's fields, so every
access site keeps identical semantics; only storage moved. The
C++ scheduler's containers stay unshared (round-6 reading). New
`__mojo_async_forget_coro` (drop a coro from every table) is
called weak-linked from `__mojo_gen_destroy`/`__mojo_gen_close`
in `runtime/fire_coro_gen.c`, so a closed coro's park entries drop
visibly to all copies (round-6 cancellation locus, destroy/close
paths).

**Mechanism proof (this host, discriminating):**
`test_coro_sched_shared_state.py` compiles `fire_async_sched.c`
into BOTH an exe copy and a dylib copy, parks a coro on a Future
in the exe copy's drive, then notifies from the DYLIB copy:
post-B PASS (`wakes parked coro (value=42)` + `forget_coro blocks
wakeup`, 2/2); the same harness on pristine baseline runtime
fails `cross-copy notify did not wake (resumed=0)`. Standalone
fallback green: `test_coro_runtime.py` 20/20 (async-sched links
sched.c WITHOUT the gen layer — copy-local path exercised).

**Discrimination of the asyncio-level surface (verbatim, both
trees measured in a detached pristine worktree + this tree):**
the pinned parking shape NEVER reaches the parking boundary on
current trees, under either the 3.15 or the 3.14 stdlib closure,
pre- or post-B (identical outcomes):

| shape | stack-switch | cpp |
|---|---|---|
| PARKING (pin shape) | RUN rc1 `No module named '_warnings'` (exe `drive_once`/`__mojo_async_run_until_complete` → dylib `mojo_raise`) | BUILD refusal by name (`Unsupported shape(s): main_async ... got CallExpr`) |
| CONTROL (trivial asyncio.run) | RUN `7` | RUN `7` |
| SS_FUTURE_TASK (create_task+Future, pure SS) | RUN rc1 `NotImplementedError: asyncio.create_task: module 'asyncio' is not compiled into this binary` | RUN rc1 TypeError not-awaitable |
| METHOD_CLOSURE (pin shape) | RUN rc1 `_warnings` (same artifact) | BUILD refusal by name (same text) |

So: SS parking = generation OK, dies at RUN on a **runtime
artifact** — compiled `warnings.py`'s top-level
`try: from _warnings import ... except ImportError:` escapes its
except clause in compiled code (the `_warnings` C accelerator is
absent by design; `fire_runtime.c` already strong-defines the
`_acquire_lock`/`_release_lock` primitives for exactly this). The
trivial control proves asyncio itself is fine; the artifact fires
only on the cpp-nested-closure entry path. cpp parking = a
**compiler refusal** at generation (eligibility locus in
`main_async`, separate from scheduling). Neither surface is the
scheduler merge's doing or its remaining blocker at the mechanism
level; both are now pinned by name.

Pin flip (`c182da557`): SS parking check now expects `7` ==
CPython (red HERE for the `_warnings` reason only, recorded in
the pin); new cpp generation-refusal check passes. Pin census
post-B: **36 pass / 4 fail** — the 4 are exactly the baseline set
(method SS `_warnings`, method cpp refusal ×2, parking SS
`_warnings`); fails did not grow.

**Exact remaining steps for (1), in order:**
1. Close the `_warnings` closure gap (separate stdlib-coverage
   bug): compiled `warnings.py`'s `except ImportError` around
   `from _warnings import ...` must catch the compiled-mode
   module-missing raise (exception-tag matching for
   ModuleNotFoundError at compiled try scopes, or a runtime
   `_warnings` stub module). When it lands, the flipped SS
   parking pin is the e2e proof (`7`); re-run the pin file on a
   healthy closure and expect 37+/0 in this doc's shapes.
2. cpp eligibility for the parking shape's `main_async`
   (`await inner(fut)` through the method-closure value is
   generation-refused under cpp while SS composes) — compiler
   locus, untouched by the scheduler merge.
3. Round-6 follow-ups only if measured shapes demand them:
   cross-sleep (SS work sleeps, cpp setter completes),
   cross-task (cpp create_task, SS awaits it), cancel-parked
   beyond destroy/close (e.g. Task.cancel paths). The shared
   tables make these visible across copies by construction;
   measure before any queue merge.

### (4) Full-file LINK caveat — CLOSED (both modes)

3.14 `contextlib.py` generated both modes (`do_imports=False`;
SS ci 302,284 B + cpp 120,876 B, cpp-mode ci 286,949 B + cpp
127,102 B — a20n468 sizes reproduced). Both TUs syntax-clean
(`gcc-mp-15 -fgimple`, `g++-mp-15 -std=c++20`, 0 errors, all
four). Both TUs then **compile to objects and LINK clean**
(generated ci.o + cpp.o + runtime objects incl. post-B
`fire_async_sched.o`, rc=0 both modes; the generated `.ci`
defines `_main` itself — a stub main was a duplicate-symbol
error, recorded) and the linked exes **run rc=0**. Caveat,
stated honestly: this is the singleton-TU link the census
measurements always used; the production per-module dylib path
re-confirms below (254 modules, 0 skips). Item (4) is closed.

### Verification (this round)

    test_coro_sched_shared_state.py -> 2/2 PASS (baseline negative
      control: cross-copy FAIL resumed=0, measured)
    test_coro_runtime.py -> 20/20 PASS (copy-local fallback links)
    test_regress_codegen_contextlib_inner_default_backend.py ->
      36 passed, 4 failed == baseline-identical set (see above);
      fails did not grow vs a20n468's 35/4 (the +1 pass is the new
      cpp parking-refusal pin)
    test_gimple.py (fresh direct run) -> 529 passed, 0 failed
      == prescribed baseline 529/0 (Δ0)
    compile_stdlib.py -> 610 passed, FAILED: 0 (0 unexpected)
    build_stdlib_dylib.py -> rc0, 254 modules, skip count 0
      (cas hits=14 misses=2: the two post-B runtime objects)
    contextlib.py 3.14: generation + syntax + object + LINK +
      run rc0, both modes (above)
    tools/dangling_doc_refs.py --ratchet -> rc0 (no gains)

No gate/bootstrap/native/full-check run (lane directive). No
compiler .py files changed (runtime C + tests only), so no
self-host proxy is owed for this round; the runtime objects are
exercised by every build above.

## 2026-12-15 (a20n483 census, commit-before-code) — base measured; (1) parking surface + full-file LINK verdict are this round's loci

Base: `f1578972ab3e450d19c409ff9e8683038fa58335` on
`work/a20n483-compile-fail-lib-contextlib-re`, host python3 =
3.15.2 (`/opt/homebrew/.../python3.15`, stdlib
`.../Versions/3.15/lib/python3.15`); the 3.14 file used for the
full-file measurements is
`/Users/mrs/net/Python-3.14.6/Lib/contextlib.py` (present).

Ancestry of the a20n468 loci (`git merge-base --is-ancestor`,
all yes): census `330adc69b`, SS leg `1048e5656`
("capturing nested defs in async bodies compose on stack-switch
(a20n468 L1+L3-SS)"), cpp leg `e4359d1ea` (a20n468 L2+L3-cpp).
Items (2)/(3)/(4-syntax) below are landed on this base; this
round's scope is exactly item (1) cross-scheduler parking (the
round-6 Option B shared-state plan below) and the full-file
LINK caveat (generation + syntax clean on both modes per
a20n468 census; LINK never attempted as an entry).

Parking re-measurement plan (verbatim pin shape,
`test_cross_scheduler_parking_stays_loud`), both backends:
generation via `compile_to_gimple_with_cpp(do_imports=False)`
under `coro.pinned(...)`, plus `fire.py build` + run under
`MOJO_CORO=stackswitch` and `MOJO_CORO=cpp` (memslot gb8), plus
the pin file's existing SS check. a20n468 recorded the surface
on this 3.15 host as a baseline-identical `_warnings` runtime
death (not the 3.14-host loud `did not complete`); this round
discriminates compiler refusal vs runtime artifact precisely:
a trivial `asyncio.run` control on the same host/base separates
"the shape is refused" from "the shape's stdlib closure dies
before main".

Option B locus census (round-6 plan, verified present on base):
SS scheduler statics in `runtime/fire_async_sched.c`
(`g_ready` :46, `g_timers` :71, `g_futwaits` :140,
`g_tasks`/`g_taskwaits` in the same file), the bounded
SS<->C++ drain alternation in
`__mojo_async_run_ss_gen` (`runtime/fire_coro_gen.c` :409-418),
the dlsym registry precedent (`__mojo_gen_dyn_register` /
`mojo_dyn_resolve`, `fire_coro_gen.c`), and the C++
priority-queue storage in `runtime/fire_async_runtime.cpp`
(never share those container objects across images per the
round-6 reading: step 1 shares at least the WAKE TABLES,
copy-local fallback for standalone links).

Full-file LINK plan: generate both TUs for the 3.14
`contextlib.py` (both modes, `do_imports=False`), syntax-check
(re-confirm a20n468), then attempt a real link of the generated
TUs with the runtime objects the tree's own link path uses
(the same objects `fire.py build` links for a tiny program),
and record the verdict (links / undefined symbols named / gcc
errors named) verbatim — generation-only is not a LINK pass.

Baselines for this round: `test_gimple.py` 529/0 (fresh-delta
only); pin file `test_regress_codegen_contextlib_inner_default_backend.py`
35 pass / 4 baseline-identical fails (method-closure SS
`_warnings`, method-closure cpp refusal + exception twin,
parking `_warnings`) must not grow.

## 2026-12-15 (a20n468 round) — (3) COMPOSED both backends (alias/direct/returned + variadic twins == CPython); (2) verified end-to-end; (4) syntax-clean; (1) parking still the named programme — doc stays open for (1) + full-file LINK caveat

Commits: census `330adc69b`, SS leg `1048e5656`, cpp leg
`e4359d1ea`. Base `655220dd7`.

### (3) Capturing nested defs read as values from coroutine bodies — FIXED, both backends

Measured build+RUN == CPython for every shape, both backends:
alias read (`f = inner; await f(1)` -> 42), direct await
(`await inner(41)` -> 42; was a silent SS `__mgco_..._inner_start:
unavailable` stub + 0), awaited-factory return
(`f = await outer(41); await f(1)` -> 42), capture-free alias
(42, star-spread form included on SS), variadic capturing twin
(42) and variadic capture-free twin (3) on both backends. Pinned
in `test_capturing_nested_read_from_coroutine_body` (12 checks).

Root causes and fixes, per leg:

* **SS (L1+L3):** a capturing nested def of an async body is a
  C++ nested closure, but eligibility admitted the alias through
  the callable-word arm whose SS resume loop dereferenced the
  `MojoAsync *` handle as a `MojoGenerator *` (rc138 crash), and
  direct awaits addressed a nonexistent `__mgco_` `_start`
  (stub+0). Fix in `mojo/middle/coro.py`: `_nested_def_captures`
  names the capturing set (the same split the hoist makes —
  capture-free nested defs are SS-hoisted and keep their loop,
  star spreads included); capturing provenance (alias binds,
  direct awaits, await-bound factory results) routes through
  `__mojo_async_run_dyn_value` under `_dyn_args_ok` discipline,
  at eligibility (`_async_awaits_ok(fn, nested)`,
  `_await_stmt_ok`'s capturing branch, `_scan_callable_word_vars`
  narrowed) and at drive (`_value_bound_names` +
  `_async_value_names_for`, guard in `_await_drive_stmts`).
* **cpp (L2+L3):** the cpp-body read spelled the bare
  `{base}_start` (captures as trailing args a call through the
  value cannot supply) and alias/await-bound locals had no
  dyn-word provenance. Fix in
  `mojo/backend_gimple/cpp_core.py`: `_cpx_ident_expr`'s nested
  arm spells `{base}_make_closure(captures...)` (capture-free
  variadic: `mojo_vararg_fn_new` wrap of the packed `_start`),
  and `_cpp_stmt` records locals bound from that read or from
  `await factory(...)` as callable words (reassignment path via
  `_cpp_reads_unknown_kind_object`).

Residual sub-boundaries (named, still loud, unchanged epistemics):
mutating captures refuse in the capture-forwarding arm on both
legs; a capturing nested def read from an async METHOD body
(site-B `_async_closure_api`) is not covered by the site-C
qualified arm and stays refused by name there; dyn-arm argument
discipline (no spreads/doubles) routes SS-unsupported argument
shapes to the cpp fallback, which composes the shapes measured
here. A nested def the SS hoist declines for reasons other than
capturing (ineligible/unthreadable capture plan) keeps its
pre-existing defined-callee stub risk on the direct-await arm —
not widened or narrowed by this round.

### (2) Variadic cpp value — verified end-to-end

Round 6's generation fix now build+RUNS == CPython on both
backends (capture-free `3`, capturing-variadic `42` under cpp;
the pin file's variadic cases pass). The round-6 environment
blocker (dylib dyld-init `__dataclass_fields__`) does not
reproduce on this base: a trivial asyncio program builds and
prints `7`, and the pins above run.

### (4) Round-1 TU errors — syntax-clean measured; LINK caveat stands

Both generated TUs for the full 3.14 `contextlib.py` pass
`gcc-mp-15 -fgimple -fsyntax-only` / `g++-mp-15 -std=c++20
-fsyntax-only` with 0 errors on this base (census section
below). The full file has still never been LINKED as an entry
(its import closure falls back per-module; those walls are
their own docs), so (4) is closed at syntax level only.

### (1) Cross-scheduler parking — unchanged programme, still loud

Not attempted: it needs the link-model decision and the
shared-state/single-runtime merge recorded in round 6 (Option B
first step there: hoist the SS scheduler state into one
`MojoSchedState` published via dlsym, share at least the wake
tables, copy-local fallback for standalone links; tests named
there). On this host (3.15 Lib) the pinned parking shape
currently dies earlier with `No module named '_warnings'` —
baseline-identical on unedited `655220dd7` (measured in a
detached worktree), as is the method-closure cpp refusal in the
same pin file; neither is this round's change and neither is
claimed fixed here. On a 3.14 host the round-5 measurement
(loud `did not complete`, never a wrong value) is the standing
boundary until the merge lands.

### Verification (this round)

    test_regress_codegen_contextlib_inner_default_backend.py (full)
      -> 35 passed, 4 failed; all 4 failures baseline-identical on
         unedited 655220dd7 (detached worktree, same host):
         method-closure SS `_warnings` runtime, method-closure cpp
         generation refusal (+ exception twin), parking
         `_warnings` runtime. No new failure from this round.
    test_capturing_nested_read_from_coroutine_body -> 12/12 PASS
    test_gimple.py (fresh direct run) -> 527 passed, 0 failed
      == baseline 527/0 at 060960a3c (Δ0); suite `gimple` PASS too
    test_await_callable_param_gimple.py -> 8/8 PASS
    test_coro_nested_async_capture.py -> 25/25 PASS
    suite stdlib-syntax -> PASS (exit 0)
    build_stdlib_dylib.py direct -> rc0, skip count 0, 254 modules
      == baseline 0 skips / 254 modules (Δ0); suite registration
      is DISABLED by its own doc (bugs/gate-stdlib-dylib.md)
    contextlib.py 3.14 generation both modes + TU syntax -> clean
      (census below)

No gate/bootstrap/native/full-check run (owner directive for
this lane). Self-host proxies/builds for the touched compiler
files were not run: the gb30 fleet build is currently red on
the prototype-spelling locus in another lane, so a from-tree
binary verdict is recorded as pending there, not assumed here;
the interpreter-path pins above are the measured evidence.

## 2026-12-15 (a20n468 census, commit-before-code) — base measured; (4) TU errors gone at syntax level; env blocker gone; (3) SS leg now admits-but-crashes (materialization locus), cpp leg still loud; (1) parking unchanged

Base: `655220dd74f1a71fa520c4442707ec6811349081` on
`work/a20n468-compile-fail-lib-contextlib-re` (`060960a3c` is an
ancestor). Prerequisites the earlier rounds named, all verified
ancestors of HEAD (`git merge-base --is-ancestor`): rounds 1-5
`2f2398fa9`, `1bd4a1190`, `7f46d71a4`, `d61aa0d65`, `125a7ff4a`;
round-6 variadic cpp fix `a6c7df6fd`; SS call-bound eligibility
`b689bce8b` landed as `27ac7c97e` (a20n117) with its run leg in
`0f9073fcf` (a20n213); `50c7d3016` (a20n200); whole-contextlib.cpp
part14 `55125e911`.

Reproduced on this base (verbatim outcomes):

* `Lib/contextlib.py` (CPython 3.14.6 file at
  `/Users/mrs/net/Python-3.14.6/Lib/contextlib.py`),
  `compile_to_gimple_with_cpp(..., do_imports=False)`: stack-switch
  OK (ci 302,284 B + cpp 120,866 B), cpp OK (ci 286,949 B + cpp
  127,102 B). The title's member-module refusal does not reproduce.
  Both generated TUs pass a syntax check (`gcc-mp-15 -fgimple
  -fsyntax-only -x c` for the `.ci`, `g++-mp-15 -std=c++20
  -fsyntax-only` for the `.cpp`, 0 errors in all four) — round 6's
  item (4) (`_fix_exception_context` undeclared, its unit's `throw`
  conversion, `exc.__cause__` on `char *`) does not reproduce at
  syntax level on this base; the full file has still never been
  LINKED as an entry, so (4) is downgraded to that caveat, not
  claimed closed here.
* Environment blocker (round 6): GONE. A trivial
  `asyncio.run(main_async())` printing `7` builds and runs `7`
  (`fire.py build`, memslot gb8), and round 6's generation-only
  variadic pins now build+RUN == CPython on both backends
  (capture-free variadic nested closure: `3` under cpp and under
  stack-switch, measured this round).
* Item (3)(a) capturing nested def read as a value from a coroutine
  body (`async def outer(n)`: `async def inner(x): return x + n`;
  `f = inner; await f(1)`): stack-switch generation now SUCCEEDS
  (make_closure present, no unavailable stub) but the built program
  CRASHES (run rc 138, backtrace through `coro_run` /
  `__mojo_coro_resume`, no stdout) instead of printing CPython's
  `42` — eligibility admits a shape whose async-enclosing capture
  materialization is broken, so the round-6 loud pin
  (`test_capturing_nested_read_from_cpp_body_stays_loud`, which
  expects refusal on both backends) is stale on the SS leg and is
  NOT a pass. cpp generation still refuses loudly by name
  (`Unsupported shape(s): main_async/outer ... got CallExpr`),
  via `cpp_core._cpx_await_expr`: `await f(1)` finds no
  `_nested_async_api` hit under the alias `f` and
  `_cpp_dyn_call_expr` admits no dynamic word for it.
* Item (3)(b) capturing nested def RETURNED from a coroutine and
  awaited through the value (`f = await outer(41); await f(1)`):
  both backends still refuse loudly by name (`Unsupported
  shape(s): main_async ... got CallExpr`) — an await-bound local
  has no admitted provenance (`_dyn_value_call_ok` is call-bound
  only; the cpp dyn-word sets have no await-bound arm).
* Item (1) cross-scheduler parking: unchanged locus (SS generation
  OK; the pinned runtime loud refusal is the round-5/6 measured
  boundary; scheduler-merge options and the decision needed are
  recorded in round 6 below — still the named remainder, not
  attempted as a census item).

Loci for this round, in order:

* L1 (SS materialization): a capturing nested async def read as a
  value (`f = inner`, `return inner`) inside an ASYNC enclosing
  stack-switch body must materialize the closure constructor with
  the enclosing body's capture BOX handles (the sync-enclosing arm
  landed in round 5; the async-enclosing read currently reaches a
  trampoline whose capture slot receives the raw param word —
  measured crash above). Fix at the read site / capture-box
  threading in `mojo/middle/coro.py` (+ `_callable_value_symbol`'s
  capturing arm in `calls_shared.py` if that is where the read
  answers), until SS build+RUN == CPython `42` for both (3)(a) and
  the materialization half of (3)(b), or eligibility refuses the
  async-enclosing read loudly by name again (crash is not an
  option; a loud refusal is the floor).
* L2 (cpp materialization + provenance): the cpp-body read of a
  site-C capturing nested def must spell
  `{base}_make_closure(captures...)` (capture names read in the
  enclosing cpp scope via the existing `_cpp_async_capture_args`)
  instead of the bare `{base}_start` that
  `module_gen._cpp_resolve_fnvalue_word` answers, and a local bound
  from such a read (or from a capture-free nested/top-level async
  fnvalue) must be recorded as a dynamic callable word
  (`_cpp_object_word_locals` / `_cpp_word_locals`) so `await f(1)`
  lowers through `_cpp_dyn_call_expr` + DynAwaiter. Mutating
  captures and the capture-free VARIADIC value (needs the
  MojoVarargFn wrap, spelling to be measured) stay loud until
  measured correct — never the bare packed `_start`.
* L3 (await-bound provenance, both legs): `f = await factory(...)`
  then `await f(...)` admitted the same way call-bound provenance
  is (SS: extend the `call_bound_names` evidence in
  `_async_awaits_ok` to a name bound from an await of a known
  async call; cpp: record the await-bound word local in
  `_cpp_stmt`'s declaration recording), sharing L1/L2's
  materialization for the factory's `return inner`. Runtime
  helpers already refuse non-callable/non-int-kind words loudly;
  eligibility must not admit a name whose provenance is weaker
  than call-bound.
* (1) parking and full-file LINK of `contextlib.py` remain named
  remainders unless L1-L3 force a decision change; neither is
  silently reclassified as done by a generation-only pass.

## 2026-12-13 (continuation round 6, a20n99 resume) — (2) variadic cpp value FIXED at generation; (1) scheduler-merge plan recorded; (3) boundary measured + pinned loud; two pre-existing master regressions named

Resume per owner directive 2026-12-13 (parked work resumes on master
as normal `bugs/hard/` entries). Doc moved back `bugs/xhard/` ->
`bugs/hard/` in `b99d9d942` (STEP 0, alone). Branch
`work/a20n99-compile-fail-lib-contextlib-re`. This round takes
PARKED remainder (2) to a fix, (1) to a planning record, (3) to a
measured+pinned boundary, and names two pre-existing master
regressions found on the way (both verified baseline-identical on
unedited HEAD `e3f2b1ee1` in a detached worktree).

### (2) Variadic nested closure on the cpp backend — FIXED (generation-verified; build+run pin added)

Root cause, measured at generation (logged `_callable_value_symbol`
for the read of `inner` in `make`'s body): `_variadic_func_shape`
was EMPTY, so the value fell through to the bare-address answer
(`_funcptr_inner` -> `_mojoasync_make_inner_start`, the PACKED
`(MojoList *, MojoDict *)` signature). Generic dispatch
(`mojo_dyn_call`) feeds a plain function pointer loose scalars, so
the callee's packed list slot received the first scalar (round-4
tree: `mojo_list_len` crash; the SS leg never had the bug because
`coro.register` registers the shape for stack-switch nested defs).
The registration was missing at ALL THREE cpp nested-registration
sites; the live one for a sync enclosing factory is site C
(`cpp_async._compile_nested_async_functions`, registering into
`_nested_async_api` — the `module_gen` nested-in-function pass is
skipped for these because site C pops them from `_async_fns` first).

Fix (this commit): register
`_variadic_func_shape[f"{base}_start"] = (n_fixed, kind)` —
capture-free only (a capturing variadic's word is
`{base}_make_closure`, which wraps itself; comptime-bracket extras
count as captures for this gate) — at
`cpp_async._compile_nested_async_functions` (after the
`_nested_async_api` registration),
`module_gen`'s nested-in-top-level-function pass (site A), and
`module_gen`'s nested-in-method pass (site B). `_own` names are the
def's RAW params through the shared `_variadic_param_shape`.

Measured post-fix at generation: shape
`{'_mojoasync_make_inner_start': (0, 1)}` registered before `make`'s
body emits; the read answers a `mojo_vararg_fn_new` temp (`.ci`
contains the wrap; pre-fix it did not). `Lib/contextlib.py`
generation is byte-identical to baseline (modulo path-derived
qualifier) in cpp mode — every variadic nested def there captures,
so nothing moves (`.cpp` identical outright).

Pins added in `test_regress_codegen_contextlib_inner_default_backend.py`:
generation wrap check (passes here), build+run cpp variadic == 3 and
capturing-variadic cpp == 42 (see the environment blocker below —
these currently cannot pass on ANY tree in this environment).

### Environment blocker (pre-existing, baseline-identical; needs its own lane)

Every `fire.py build` program currently dies in the
`libmojostdlib` dyld initializer before `main`:
`_colorize_Theme_no_colors` -> `_mojo_dispatch_getattr` ->
`AttributeError: __dataclass_fields__`. Measured identical on:
this tree post-fix, this tree pre-fix (pristine code), the unedited
`e3f2b1ee1` baseline worktree, and with a private `GMOJO_HOME`
(fresh CAS dylib built by this compiler) — a trivial
`print(7)` asyncio program fails the same way. So build+run
verification of ANY shape is blocked in this environment today;
this round verifies at generation level + stdlib equivalence
instead (below). Root cause is in stdlib `colorize`/`dataclasses`
compiled init codegen on master — outside this doc's loci; flagging
for the parent/integrator as its own bug.

### New pre-existing regression found: SS leg of the variadic pin now build-refuses

The round-5 SS variadic pin shape (`f = make(); await f(1, 2, k=3)`
in `main_async`) now FAILS TO BUILD under `MOJO_CORO=stackswitch`
on unedited HEAD too (measured both trees): generation refuses
`main_async` ("Unsupported shape(s)... (got CallExpr)").
Locus, traced: `coro._async_awaits_ok`'s FIRST loop
(`mojo/middle/coro.py:5111`) returns False via
`_bare_await_callee_refused` (:5050: callee `f` is body-bound and
not in `_scan_callable_word_vars` (:4607), which deliberately
excludes call-bound locals) — before the dyn-value arm
(`_dyn_value_call_ok` :4495, admitted via `call_bound_names`
computed at :5146) is ever consulted. Fix sketch for a future
round (eligibility blast radius; not this slice): compute
`shadow_names`/`call_bound_names`/`double_names` BEFORE the first
loop and exempt a callee `_dyn_value_call_ok` admits. The existing
SS check in the pin file therefore currently fails at build on
master independent of this round — baseline-identical, named here
so nobody re-derives it.

### (3) Capturing nested defs read as values from coroutine bodies — measured boundary, pinned loud

Both candidate shapes BUILD-REFUSE loudly by name on BOTH backends
(measured this round, `fire.py build`): (a) `async def outer(n)` +
nested capturing `inner`, `f = inner; await f(1)`; (b) `return inner`
from `outer`, awaited through the value in the caller. Refusal
locus: the same eligibility gate as above — a local bound from a
nested-def name (a) or from an awaited factory (b) has no
call-bound/param provenance `_dyn_value_call_ok` admits, and the
cpp pre-filter refuses the `await <CallExpr>` shape the same way.
Pinned in the test file
(`test_capturing_nested_read_from_cpp_body_stays_loud`, both shapes
x both backends, 'Unsupported shape' needle).

Next steps if composed (recorded so the next round need not
re-derive): eligibility admission alone is NOT sufficient — the
cpp-body read path (`cpp_core._cpx_ident_expr`'s `@@FNVALUE` arm ->
`module_gen._cpp_resolve_fnvalue_word`) answers the bare `_start`
for site-C units, whose signature takes trailing captures; the
read site must instead spell `{base}_make_closure(captures...)`
with capture names read in the enclosing cpp scope (mirroring
`_callable_value_symbol`'s cxx `_cap_api` arm, which site-C units
never reach because that function does not consult
`_nested_async_api`). For SS-hoisted (A3) nested defs read from a
cpp body, the `.ci` make_closure exists but expects int64 BOX
handles — the cpp read site would have to box each capture first
(box shims exist; cpp-preamble declarations may not) — larger step,
keep loud until then.

### (1) Cross-scheduler parking — planning record (scheduler merge)

Decision needed first (link-model). Options, with loci:

* **A. Single-runtime link.** Link `fire_async_sched.c` +
  `fire_async_runtime.cpp` only into the dylib; the exe imports
  them. Loci: `driver.py:285-333` (CAS objects linked into exe
  when generated C references them), `fire.py:1522-1553` (same for
  direct builds), stdlib dylib build. Cleanest semantics (one
  static state by construction) but largest blast radius:
  single-TU/`do_imports=False` link tests that gcc-link generated
  `.ci` + runtime objects directly, and standalone runtime tests
  (`runtime/test_fire_async_sched.c` links sched WITHOUT the
  generator layer), all assume exe-side copies exist.
* **B. Shared-state registry (recommended first step).** Hoist the
  SS scheduler's static state (`runtime/fire_async_sched.c`:
  `g_ready` :46, `g_timers` :71, reactor fd+regs :113-141,
  `g_futwaits` :140, `g_tasks`/`g_taskwaits` :181-186) into one
  heap `MojoSchedState` published via `dlsym(RTLD_DEFAULT)`
  (precedent: `mojo_dyn_resolve`/`__mojo_gen_dyn_register` in
  `runtime/fire_coro_gen.c:340-388`). Each copy's entry points
  (`__mojo_async_run_until_complete` :358,
  `__mojo_async_notify_future` :157, task register) operate on the
  shared struct; copy-local singleton fallback when dlsym finds no
  publisher (standalone tests). Init-once under the existing
  single-threaded cooperative assumption, published pointer via
  atomic exchange. The C++ scheduler's ready/timer storage is
  C++ containers (`runtime/fire_async_runtime.cpp:69`
  `std::priority_queue`) — do NOT share those objects across
  images; either port cpp ready/timer storage to the same C-array
  layout or keep cpp state local and share only the WAKE TABLES
  (futwaits + taskwaits) in step 1: with wakeups landing in the
  shared table, the existing bounded alternation
  (`fire_coro_gen.c:431-453`, <=9 rounds draining both schedulers
  via dlsym) then suffices for the pinned parking shape, because
  each copy still drives only its own coro type. Full queue merge
  (one ready queue, one driver) is the follow-up if timer/task
  cross-shapes demand it (a cross-sleep currently parks in the
  wrong copy's timer heap; alternation drains both copies'
  timers, so even that may suffice — measure before merging
  queues).
* **C. Wake-forwarding only** (forward `set_result` notifications
  cross-image via dlsym, keep per-copy tables): insufficient
  alone — timers and taskwaits stay invisible across copies.

Wake ordering (both options): notification must only ENQUEUE the
waiter (current `__mojo_async_notify_future` already never resumes
inline; keep that invariant — the resumer is whoever's run loop
pops it). Cancellation: add a shared-table forget operation
called from the gen-close paths (`fire_coro_gen.c`
`__mojo_gen_close` family) so an abandoned parked coro's futwait /
taskwait entries are dropped visibly to both copies.
Tests that prove it: the P3 pin
(`test_cross_scheduler_parking_stays_loud`) flips from loud
TypeError to `7` == CPython on both backends; add cross-sleep
(SS work sleeps, cpp setter completes the future), cross-task
(cpp `create_task`, SS awaits the task), and cancel-parked shapes;
`runtime/test_fire_async_sched.c` + `test_fire_coro_gen.c`
standalone links must stay green under the copy-local fallback.
Until a merge lands, the shape stays loudly refused by name
(current pin), never the silent wrong `0`.

### (4) Round-1 TU errors — untouched

Different loci (`_fix_exception_context` nested helper, `throw`
conversion, `exc.__cause__` on `char *`); not intersected by this
round's files. Still named, still loud at gcc time on a full-file
`contextlib.py` compile (which has still never been LINKED).

### Verification (this round)

    test file generation checks (contextlib SS compile, reduced
      shape tag dispatch + closure factory) -> PASS (3/3, in-process)
    variadic cpp generation pin -> PASS (wrap in .ci; debug-logged
      _variadic_func_shape={'_mojoasync_make_inner_start': (0, 1)};
      pre-fix: bare _funcptr_inner, empty shape)
    Lib/contextlib.py (3.14) cpp generation mine vs baseline ->
      .cpp identical; .ci identical modulo path-derived qualifier
    compile_stdlib.py -> 610 passed, FAILED 0 (0 unexpected) == baseline
    build_stdlib_dylib.py -> EXIT 0, 1 module skipped == baseline
    build+run pins (variadic cpp/capturing cpp, item-3 loud x4,
      controls) -> BLOCKED by the pre-existing dylib dyld-init
      failure above on every tree incl. unedited baseline
      (item-3 loud pins refuse at generation, before the dylib
      matters; variadic build+run pins await a healthy dylib)

## 2026-12-13 — PARKED (cold-resume record; owner directive 2026-12-13)

Parked by owner directive: accumulated work lands to master as-is;
this doc moves `bugs/hard/` -> `bugs/xhard/` for later resumption.
All rounds below this section are the accumulated Status history
(kept intact). This section is the complete resume state.

**Where:** worktree `work/a20aw-compile-fail-lib-conte`,
branch `work/a20aw-compile-fail-lib-conte`, claim
`a20aw-compile-fail-lib-conte` (registered via tools/control.py by
the parent session; NOT released by the parked worker -- the
landing stack owns claim lifecycle from here).

**Commits on the branch (oldest first):**

* `2f2398fa9` CODEGEN: bridge A3 protocol methods into cpp _async_api;
  register struct captures. — contextlib.py compiles under the
  default backend (was refused on `inner`); cpp nested-closure
  struct-capture preamble registration.
* `1bd4a1190` CODEGEN: loud refusal for await-through-returned-closure;
  runtime-tag protocol dispatch on stack-switch. — bare-name await
  whitelist (unknown names -> SS-ineligible -> cpp fallback or its
  loud refusal, never stub); `async with` over method-produced
  managers dispatches correctly (MRO + tag dispatch in emit_methods).
* `7f46d71a4` CODEGEN: await-through-value composition (SS leg landed;
  mixed-subtree leg loud). — `__mojo_async_run_dyn_value` runtime
  helper (bound-method unwrap, kind discipline), kind recording in
  handle struct + mgen registry, drive arm + provenance eligibility,
  capture-free nested value materialization.
* `d61aa0d65` CODEGEN: C++->SS composition leg (A3 dyn-ops registration
  + DynAwaiter SS mode); loud kind refusal on cpp dyn awaits. —
  trampoline dyn registration, DynAwaiter stack-switch driving mode
  (pad-contained `__mojo_async_run_ss_gen`), chained instance-call
  dispatch in cpp bodies, non-int kind refusal in DynAwaiter.
* `125a7ff4a` CODEGEN: mixed-mode param callee + capturing closure
  materialization; parking boundary measured. — cpp `_start` return
  registration + `_quick_type` arm; `_async_value_api` A3 scan +
  `_cpp_async_value_names` union; `__mojo_async_run_gen`/
  `__mojo_gen_retval`/`iscoroutine` dyn fallback; emit_c env
  trampoline + make_closure for capturing nested defs; bounded
  SS<->C++ drain alternation in `__mojo_async_run_ss_gen`.

**What landed, per round (measured build+RUN vs CPython unless noted):**

* R1: `Lib/contextlib.py` (3.14.6) compiles under BOTH backends
  (SS ci 383,393 B + cpp 106,221 B). Reduced inner shape TU
  syntax-clean + links.
* R2: method-produced-manager `async with` correct on SS (inherited,
  override-wins, param/local/direct); no-protocol manager loud
  rc=1. Returned closures: SS loud refusal (was stub+0/crash),
  cpp refusal; sync-fn closures ran correct under cpp already.
* R3: SS composition leg — returned sync-fn closures compose on
  both backends (42; sleep inside; exceptions propagate); non-int
  kinds loud TypeError on SS; method closure loud (cpp->SS leg
  missing then).
* R4: C++->SS leg — returned METHOD closure awaiting A3 `work`:
  **42 on both backends** (was loud TypeError / generation
  refusal); exception form `caught` on both; sleep form 42 on
  both. Cpp wrong-kind silent print (double bits as int) fixed to
  loud TypeError on both backends.
* R5: param-callee in DEFAULT MIXED mode fixed (42 both backends;
  three stacked loci: void return registration, A3 fnvalue
  resolution in cpp bodies, run_gen dyn fallback). Capturing and
  variadic nested closures returned as values compose on SS
  (int capture 42, str capture 6, variadic 3, variadic+capture 42).
  Parking: bounded alternation implemented and measured
  insufficient (below).

**Measured evidence at park time (round-5 final state):**

* Pins `test_regress_codegen_contextlib_inner_default_backend.py`:
  22/22 PASS (contextlib compiles SS; reduced shape; returned
  closures compose/refuse per backend; forward-await guard;
  method-manager dispatch inherited+override; param-callee mixed;
  capture/variadic composition; parking loud).
* Sibling part-tests (8 files incl. scaffold 11/11): PASS.
* `test_coro_nested_async_capture.py`: 24/24.
* `test_gimple.py`: 486 passed / 10 failed — identical failure set
  to round-4-HEAD baseline (detached worktree comparison).
* Generator runner: 567/1 (standing `star_args_async_method_aexit_shape`
  link failure only, also on baseline).
* Header scan: 77/25 — identical on baseline (pre-existing census drift).
* Stdlib (direct `compile_stdlib.py` + `build_stdlib_dylib.py` vs
  detached round-4-HEAD baseline worktree): 610 passed / FAILED 0
  (0 unexpected); dylib skips 0 — identical before/after.
* Self-host proxies for changed compiler files (coro.py,
  calls_shared.py, module_gen.py): OK at their round checkpoints.

**Exact remaining items (in order), loci and next steps:**

1. **Cross-scheduler parking (scheduler merge).** Smallest shape:
   SS `work(fut)` awaiting a Future only a C++ task completes
   (setter created via `asyncio.create_task` inside a cpp nested
   closure; round-5 P3 shape in the test file
   `test_cross_scheduler_parking_stays_loud`). Current: SS drive
   alternates SS/C++ drains (≤9 rounds in
   `__mojo_async_run_ss_gen`, fire_coro_gen.c) and still reports
   did-not-complete. Measured root: duplicate-runtime state --
   exe and `libmojostdlib.dylib` each carry their own SS ready
   queues/futwait tables/timer heaps; the C++ setter's
   `set_result` wakes the waiter in its copy, invisible to the
   copy driving. Merge requirements: one ready queue + one
   futwait registry shared by both copies (single-runtime link or
   shared-state registry), wake ordering (SS->C++ completion must
   schedule the C++ waiter without inline resume), cancellation
   (abandoned parked coro closable across schedulers). Until
   then: loud TypeError by name, pinned.
2. **Variadic nested closure on the cpp backend crashes**
   (`mojo_list_len` on a non-list; verified identical on round-4
   tree -- pre-existing). SS side composes correctly (round 5).
   Locus: cpp variadic closure args/kwds packing at the call
   (`_cpp_dyn_call_expr` / make_closure wrap in cpp_async.py).
   Next step: reproduce with the V shape from the test file under
   `MOJO_CORO=cpp`, inspect the packed (args, kwds) the trampoline
   receives vs `_start`'s expected (packed, dict) order.
3. **Capturing nested defs read as values from C++ coroutine
   bodies**: loud null-word refusal (materialization is a
   `.ci`-side emission; the `cxx` spelling in
   `calls_shared._callable_value_symbol` returns None for the
   capturing arm). Next step: emit the make_closure construction
   in cpp bodies too (env construction from captures in cpp
   scope, mirroring the existing cpp-closure arm at
   `_cap_api`), or refuse at eligibility in cpp units by name.
4. **Round-1's 3 full-file TU errors** (pre-existing on both
   backends, generation-only status quo): `_fix_exception_context`
   undeclared in AsyncExitStack.__aexit__'s unit; that unit's
   `throw` conversion; `exc.__cause__` on `char *` in
   _AsyncGeneratorContextManager.__aexit__. Loci: nested-helper
   compilation in cpp_async + exc-arg typing. Untouched by
   rounds 1-5 (different loci); left named.

**Blockers:** none for resumption. The parking item needs a
link-model decision (single runtime copy vs shared-state registry)
-- that is the first decision a resumer must make; everything else
is bounded work at named loci.

**Unverified caveats (honest):** full-file `contextlib.py` has
never been LINKED (only generated, both backends; its TU still has
the 3 errors in item 4). Composition pins cover return shapes
through factories/decorators, not arbitrary user await-through-value
traffic (args are eligibility-restricted: literals/idents only, no
star spreads, no double-typed names -- those keep refusals).
`__mojo_gen_dyn_register` resolves the registry via
`dlsym(RTLD_DEFAULT)` from `fire_coro_gen.c` (Linux `-ldl` link
dependence is the tree's existing posture; macOS gate measured).
The SS membership proof's shape fallback (handle-kind byte +
allocation guards in `__mojo_async_run_ss_value`) is heuristic for
words neither registry knows -- documented at its definition.

## 2026-12-13 (continuation round 5) — mixed-mode param callee fixed; capturing closures materialized; parking boundary measured

### (1) Param-callee under the DEFAULT MIXED backend — FIXED (42 == CPython, both backends)

`async def drive(cb): await cb(41)` with `main_async` awaiting
`drive(work)`: generation always worked; the LINK-mode build failed
in layers, each measured and fixed at its locus:

* `variable or field '__arun1' declared void` — the SS-rewritten
  `asyncio.run` temp inferred void because C++ `_start` return types
  were never registered (`func_return_types[<base>_start]` now set at
  every cpp registration site, and `_quick_type` gained the
  `_async_api` arm beside `_generator_api`'s). Single-TU masked it
  (my first syntax check was vacuous — gcc treats `.ci` as linker
  input without `-x c`).
* `cb == 0` at runtime — the `work` value in C++ bodies resolved
  through registries that only know C++-lowered units:
  `_cpp_async_value_names` (built from post-hoist stmts, where the
  SS-lowered `work` no longer appears as async) and
  `_async_value_api` (no `_generator_api` scan) both missed it.
  Both now union the stack-switch registrations.
* `ValueError: a coroutine was expected` — `__mojo_async_run_gen`
  rejected the C++ handle from the mgen registry check. It (and
  `__mojo_gen_retval`, `__mojo_async_iscoroutine`) now fall back to
  the dyn registry: schedule+drain, take_exc staged back into SS
  exception state, retval read through the ops. Result: **42 on
  stack-switch and cpp**.

### (2) Capturing/variadic nested defs returned as values — LANDED (SS)

The `emit_c` trampoline now emits, for capturing nested defs, the
closure constructor the C++ backend has: env struct of int64 box
handles + `(env, own...)` trampoline forwarding to `_start(own...,
caps...)` + `{base}_make_closure(caps...)` (bound method, or
MojoVarargFn wrap when variadic — `_variadic_param_shape` shared).
`_callable_value_symbol` constructs it at the value site (capture
reads are the enclosing body's box handles). Measured build+RUN ==
CPython on stack-switch: int capture (42), str capture (6), variadic
capture-free (3), variadic+capture (42). The variadic shape still
**crashes on the cpp backend** (`mojo_list_len` on a non-list) —
verified identical on the round-4 tree, pre-existing there, not
this round's locus; named below. Capturing shapes read from C++
coroutine bodies keep the loud null-word refusal (the env
construction is a `.ci`-side emission).

### (3) Cross-scheduler parking — bounded attempt measured insufficient; boundary recorded

Smallest shape (`work(fut)` SS awaiting a Future; cpp `inner`
creates a cpp `setter` task that completes it): with bounded
SS↔C++ drain alternation in `__mojo_async_run_ss_gen` (drive SS
loop bypassing `run_gen`'s force-finalize — measured silent wrong
`0` before — probe completion via `__mojo_coro_resume` return,
drain the C++ scheduler via dlsym between rounds, ≤9 rounds) the
shape still refuses loudly ("did not complete"). The precise
boundary: **duplicate-runtime scheduler state**. The executable
and `libmojostdlib.dylib` each carry their own SS ready queues,
futwait tables and timer heaps (measured split binding earlier);
the C++ setter's `set_result` wakes the waiter in ITS copy's
futwait table, invisible to the copy driving the SS loop here.
Interleaving therefore needs a scheduler merge: one ready queue /
one futwait registry shared by both copies (single runtime link,
or a shared-memory registry keyed from both), plus wake ordering
(SS→C++ future completion must schedule the C++ waiter without
resuming it inline) and cancellation (a parked SS coro whose
awaiter is abandoned must be closable across schedulers).
Until that lands this shape stays loudly refused by name — never
the silent `0` the force-finalize used to produce (fixed here:
parked handles now read as not-done).

### (4) Round-1 TU errors

Untouched (different loci; the `_fix_exception_context` nested-helper
and `exc.__cause__` shapes do not intersect this round's files).

### Remaining (named, all loud)

* Cross-scheduler parking above (scheduler merge programme).
* Variadic capture-free nested closure on the **cpp** backend
  crashes in `mojo_list_len` (pre-existing on round-4 tree,
  verified; args/kwds packing at that call site).
* Capturing nested defs read as values from C++ coroutine bodies:
  loud null-word refusal.
* Round-1's 3 full-file TU errors.

### Verification

    test_regress_codegen_contextlib_inner_default_backend.py -> 22/22 PASS
    sibling part-tests (8 files) -> all PASS; scaffold 11/11
    test_coro_nested_async_capture.py -> 24/24 PASS
    test_gimple.py -> 486/10 identical failure set to baseline
    test_gimple_generator_runner.py -> 567/1 (standing star_args only)
    test_runtime_header_scan.py -> 77/25 identical on baseline (pre-existing)
    proxies coro.py / calls_shared.py -> OK
    compile_stdlib.py -> 610 passed FAILED 0 (0 unexpected) == baseline
    build_stdlib_dylib.py -> skips 0 == baseline

## 2026-12-13 (continuation round 4) — C++→SS leg LANDED; cpp wrong-kind print fixed to loud refusal

The remainder scoped in round 3 is closed for every measured shape.
The method-nested closure (`inner` awaiting stack-switch `work`)
now runs **CPython-correct on BOTH backends** (42; exception
propagates as `caught`; sleep inside the callee completes), and the
cpp side's silent wrong print for non-int await-through-value
results is a loud TypeError by name on both backends.

### (1) C++→SS leg

* **Registration**: every stack-switch `_start` trampoline now also
  calls `__mojo_gen_dyn_register(h, kind)` (fire_coro_gen.c), which
  builds a per-kind `mojo_dyn_async_ops_t` record (new trailing
  `is_stackswitch` flag) and registers it in the dyn registry via a
  `dlsym`-resolved `mojo_dyn_async_register` (weak-import measured
  ignored by this toolchain; the registry stays in
  fire_async_runtime.cpp). Async generators are not registered
  (kind 'g' skipped inside).
* **Driving**: the generated `_mojoasync_DynAwaiter` gained a
  stack-switch mode — `await_suspend` drives the handle
  synchronously via `__mojo_async_run_ss_gen` (SS scheduler under a
  local exc landing pad, the `__mojo_gen_close` containment
  pattern, so a body exception can never longjmp across the C++
  frame) and tail-resumes the caller (`return caller_h`; a void
  return would suspend it forever, since nothing rings its
  continuation). The SS driver is `dlsym`-resolved in the awaiter
  so cpp-only links without `fire_coro_gen.c` still link
  (measured regression there first, fixed). `await_resume` refuses
  a still-parked SS handle by name instead of reading a value word
  that does not exist (the cross-backend scheduling deadlock case:
  SS callee waiting on something only a C++ task can resolve).
* **Provenance admission** (cpp side): chained instance calls
  `Deco()(work)` now dispatch to `__call__` in C++ bodies
  (`_cpx_call_callexpr`), and `_cpp_method_call_returns_closure`
  resolves the constructor-chained spelling, so the factory result
  is an admitted callable word there too (was: `(ctor_result)(args)`
  hard g++ error / generation refusal).

### (2) Cpp wrong-kind silent print — fixed to loud refusal

The DynAwaiter now refuses non-int/non-void result kinds by name
(same discipline and message as the SS helper) before reading the
value word: double and bool await-through-value results that
printed bit patterns (`4631037423076245504`, `1`) now raise
`TypeError: awaiting a callable value whose result is not a plain
int is not supported on this backend` on BOTH backends. Typed
awaiters (known callees) are unaffected.

### Measured (build+RUN vs CPython)

| shape | stack-switch | cpp |
|---|---|---|
| returned method closure awaiting A3 work | **42 == CPython** | **42 == CPython** (was generation refusal) |
| same, work raises ValueError | `caught` == CPython | `caught` == CPython |
| same, work sleeps first | **42 == CPython** | **42 == CPython** |
| sync-fn closure int (round 3) | 42 | 42 |
| double / bool result closures | loud TypeError rc1, no output | loud TypeError rc1 (was silent wrong print) |

### Remaining (named, not silent)

* SS callee parked on a C++-only event/future/task: the synchronous
  SS drive returns incomplete and the await refuses loudly
  ("did not complete (cross-backend scheduling not modelled)").
  True interleaving needs the SS scheduler + C++ scheduler to share
  a ready queue -- the actual remaining design item.
* Param-callee shape (`await cb(x)` on a parameter) under the
  default mixed backend: pre-existing loud gcc build failure
  (cpp-only mode runs it correctly) -- a direct-await construction
  gap for C++ units from SS bodies, separate locus.
* Capturing/variadic stack-switch nested defs returned as values:
  word 0 at materialization -> helper's loud null refusal.
* Round 1's 3 full-file TU errors (different locus, untouched).

### Verification

    test_regress_codegen_contextlib_inner_default_backend.py -> 16/16 PASS
    sibling part-tests (8 files incl. variadic closure, instance
      dunder, return-runs-aexit) -> all PASS
    test_async_runtime_scaffold.py -> 11/11 PASS
    test_coro_nested_async_capture.py -> 24/24 PASS
    test_gimple.py -> 486/10 identical failure set to baseline
    test_gimple_generator_runner.py -> 567/1 (standing star_args only)
    test_runtime_header_scan.py -> 77/25 identical on baseline (pre-existing)
    proxies coro.py / module_gen.py -> OK (new symbols present)
    compile_stdlib.py -> 610 passed FAILED 0 (0 unexpected) == baseline
    build_stdlib_dylib.py -> skips 0 == baseline

## 2026-12-13 (continuation round 3) — composition landed where provable; mixed-subtree leg remains loud

Attempted the composition design recorded below. Result: the
stack-switch -> value leg is LANDED and correct-vs-CPython where
provable; the C++ -> stack-switch leg (a C++ coroutine awaiting a
stack-switch coroutine through a value) remains a loud runtime
TypeError, for the precise reason measured below. Doc stays open
for that leg (plus round 1's 3 pre-existing full-file TU errors,
untouched — they do not share this locus).

### Landed

* **Runtime helper** `__mojo_async_run_dyn_value(cvar, fnword, args,
  kw)` (`runtime/fire_async_runtime.cpp`): calls the callable word
  through `mojo_dyn_call` (bound-method words unwrapped first --
  measured: dyn_call alone called the trampoline with the first user
  argument in the env slot and crashed in the body), then drives the
  returned handle: stack-switch handles via the native resume loop
  with wait-descriptors forwarded on `cvar`; C++ handles by
  scheduling + synchronous scheduler drain, with `take_exc`
  converted back into the stack-switch exception state. Cross-TU
  references are `dlsym`-resolved (weak-imports measured ignored by
  this toolchain; a scaffold-style link without the other runtime
  TUs must still link). Non-int result kinds are refused with a
  TypeError BEFORE driving -- never reinterpreted bits (measured
  why: the C++ side today prints double bits as an integer).
* **Kind recording**: every stack-switch `_start` trampoline records
  its result kind (`__mojo_gen_set_kind`, in the handle struct AND
  the mgen registry); C++ dyn-ops records carry a trailing
  `value_kind`. The membership proof had to survive the exe/dylib
  duplicate-runtime link -- measured split binding (trampolines
  register in the executable copy, the helper bound the dylib copy,
  registry-only check missed every self-minted handle): the SS
  branch therefore lives in `fire_coro_gen.c`
  (`__mojo_async_run_ss_value`: registry first, handle-kind byte
  with allocation-shape guards second).
* **Compiler**: await-through-value drive arm in
  `_await_drive_stmts` (args packed kinded exactly as the C++
  param-callee arm packs them), eligibility by provenance
  (`_dyn_value_call_ok`: shadow-bound from a call in the same body,
  no star spreads, no double-typed names); value materialization
  for capture-free hoisted nested defs in `_callable_value_symbol`
  (qualified-base `_funcptr_` arm; capturing/variadic nested defs
  keep the null word, which the helper refuses loudly); closure-api
  reads in method bodies no longer lose to the var_types shadow
  gate; chained instance calls `factory()(...)` dispatch to
  `__call__` in ordinary bodies (was literal-0 stub).

### Measured (build+RUN vs CPython, both backends unless noted)

| shape | stack-switch | cpp |
|---|---|---|
| returned sync-fn closure, int result (sleep inside) | **42 == CPython** | 42 == CPython |
| returned closure raising ValueError | `caught` == CPython | `caught` |
| returned closure, double result | loud TypeError rc1, no output (cpp today prints float bits as int -- pre-existing there) | same pre-existing wrong print, untouched |
| returned closure, str/bool result | loud TypeError rc1 | pre-existing wrong print (`1` / pointer-as-int), untouched |
| returned method closure (`inner` awaits A3 `work`) | builds; **loud TypeError rc1** (inner's C++ await of the A3 handle finds no dyn record -- the unlanded leg) | refused by name at generation |
| `await anext(g)` in `__aenter__` | refused by name at async-with check (round 2) | 41 == CPython (round 2) |
| param callee `await cb(x)` | refused (pre-existing gcc error in mixed mode, loud) | 42 == CPython |

### Remaining gap (precise)

C++ -> stack-switch composition: a C++ coroutine awaiting a value
that constructs a stack-switch handle needs (a) dyn-ops registration
for A3 handles at `emit_c` trampoline construction (is_done /
value_word / destroy / take_exc over `MojoGen`, kind from the new
handle field -- the wiring now exists on the SS side), and (b) a
DynAwaiter driving mode for such handles: `await_suspend` must run
the A3 resume loop forwarding wait-descriptors as its own yields
instead of scheduling the handle on the C++ ready queue (resuming a
`MojoGenerator *` as a `coroutine_handle` is corruption). Until
then any subtree mixing backends through a value boundary refuses
loudly (compile-time on cpp, converted TypeError on SS) -- never a
stub, never bits.

### Verification

    test_regress_codegen_contextlib_inner_default_backend.py -> 13/13 PASS
      (round1/2 pins + composition: sync-fn closure sleep+int runs
       both backends, exception propagation, double loud, method
       closure loud-no-wrong-output)
    sibling part-tests (decorator_shape, aexit_vararg, param_callee,
      variadic_closure, untyped_manager, return_runs_aexit,
      vararg_aexit, instance_dunder) -> all PASS
    test_async_runtime_scaffold.py -> 11/11 PASS (weak/dlsym link discipline)
    test_coro_nested_async_capture.py -> 24/24 PASS
    test_gimple.py -> 486/10 == round-2 baseline (identical failure set)
    test_gimple_generator_runner.py -> 567/1 (standing star_args only)
    test_runtime_header_scan.py -> 77/25 == baseline (pre-existing census drift, untouched headers)
    proxies coro.py / calls_shared.py -> OK
    compile_stdlib.py -> 610 passed, FAILED 0 (0 unexpected) == baseline
    build_stdlib_dylib.py -> skips 0 == baseline

## 2026-12-12 (continuation) — (2) fixed correct vs CPython; (1) loud refusal + composition design recorded

The two remainders named in the entry below, in order. Measured shapes
are build+RUN BIT-EXACT vs CPython unless marked REFUSED.

### (2) Stack-switch `async with` over a method-produced manager — FIXED (correct dispatch)

`mojo/backend_gimple/emit_methods.py`, in `_lower_method_call` beside the
existing `(struct, method)` generator-method hit:

* **MRO resolution** (`_gm_api_via_mro`): a compiled async method is
  registered under its DEFINING struct only, so `cm.__aenter__()` on a
  subclass instance (protocol inherited, `CM(Deco, ACM)`) missed and
  stubbed. The lookup now walks `_struct_bases` (declaration order,
  visited-set bounded) and constructs through the owner's api, receiver
  explicitly cast to the owner pointer (gcc rejects the uncast
  incompatible-pointer assignment a typed subclass local would make).
* **Runtime-tag dispatch** (`_lmc_async_protocol_tag_dispatch`): when the
  receiver's static type has no protocol at any MRO level — the
  `async with self._recreate_cm():` shape, declared return = decorator
  base, runtime object = subclass — one arm per struct whose MRO
  resolves the method, selected on `mojo_read_type_tag_safe(recv)`,
  mirroring round 1's bridge keying and the C++ backend's
  `_cpw_async_with` table. No arm -> catchable `TypeError` at run time.
  Restricted to `__aenter__`/`__aexit__` with side-effect-free
  arguments (each arm re-lowers through `_lmc_generator_method`):
  exactly the fabricated protocol calls, never a guessed pick.

Measured (stack-switch, build+run == CPython): parameter manager,
`self._recreate_cm()` in a method, local typed manager, direct
variable manager — all `enter/body/exit`; subclass OVERRIDE wins
(`sub enter/body/sub exit`); constructor manager unchanged-correct;
manager with no protocol at all fails loudly (rc 1, no body output;
CPython raises TypeError likewise). Under `cpp` the same shapes either
already ran correct (method/override/direct) or refuse as before
(parameter manager — pre-existing cpp limitation, untouched).

### (1) Awaiting a returned nested closure — LOUD REFUSAL (design decision, evidence below)

**Decision taken: refuse loudly at eligibility, do not half-compose.**
Composition cannot be proven sound per-shape today: the awaited callee
is a VALUE, so whether its subtree is C++-pure (drivable via dyn ops)
or awaits stack-switch functions (no dyn record exists for A3 handles;
the C++ DynAwaiter already throws "object is not awaitable" there) is
unknowable at the call site. A composition that works only for the pure
subtree silently diverges (runtime TypeError) for the mixed one —
worse than an honest compile refusal naming the function.

Landed (`mojo/middle/coro.py`): the bare-name arm of `_await_stmt_ok`
trusted spelling alone (`await f(...)` for ANY bare name), emitting
`__mgco_<f>_start` calls no backend defines for returned closures,
imports, `anext`, or parameter callees — all measured stubbing to
`unavailable in compiled mode` + `0` (or crashing). It now whitelists
only what this backend actually emits a `_start` for
(`_bare_async_callable_ok` / `_bare_async_gen_ok`, twin tables
`_TOP_ASYNC_FNS` / `_TOP_ASYNC_GEN_FNS` filled per `lower()` call,
on-demand callee eligibility with a cycle guard, body-local shadowing
excluded, nested defs of the same body allowed). Non-whitelisted shapes
make the containing function stack-switch-INELIGIBLE: C++ fallback
(correct where it has an arm — sync-fn nested closures and `anext`
`__aenter__` now run correctly under cpp, measured) or its own loud
generation refusal. Also fixed in passing: `_async_awaits_ok` /
`_async_for_ok` now walk ONE scope (`stop_at_defs`) — judging `main`
on `outer`'s awaits against `main`'s name sets refused a working
doubly-nested async-for shape (found by the generator-runner
before/after diff; now builds and prints CPython's `15`).

Measured (build+run): returned-method-closure — SS **REFUSED**
(`cannot compile module: function(s) main_async`), cpp REFUSED, was
stub+`0` / crash. Returned sync-fn closure — SS REFUSED (was stub),
cpp runs `42` == CPython. `await anext(g)` `__aenter__` — SS REFUSED
by name at the async-with check (was: A3-"eligible" stub `_start`),
cpp runs `41` == CPython. Forward bare-name await of a later-defined
own-module def, nested-in-body awaits, async-for over own-module
generators: unchanged-correct on SS (whitelist guards measured).
Imported bare-name await measured stubbing today (`__mgco_afn_start`)
— refused on SS now, no working shape lost.

**Composition design (the named remainder — first-class async-callable
values).** Handles: A3 = `MojoGenerator *` (`fire_coro_gen.c`, live
registry `mgen_reg_has`); C++ = `MojoAsync *` + a `mojo_dyn_async_ops_t`
record registered from each `{base}_start`
(`fire_async_runtime.cpp: mojo_dyn_async_register`). Conversion points
that must land together:

1. *SS -> C++ handle*: a runtime helper (e.g.
   `__mojo_async_run_dyn_word(handle) -> int64_t`) in
   `fire_async_runtime.cpp`: dyn-ops lookup (miss = the
   "a coroutine was expected" ValueError convention), schedule +
   drain the C++ scheduler reentrantly from inside the stack-switched
   body, `take_exc` -> `mojo_exc_*` + `mojo_raise`, `value_word` ->
   result, then unregister+destroy (DynAwaiter ownership). Declared to
   A3 bodies via `coro.register`'s extern tables; emitted by
   `_await_drive_stmts` as a new arm for await-through-value.
2. *C++ -> A3 handle*: register dyn ops for A3 handles at construction
   (the `emit_c` trampoline template in `coro.py`): `is_done` needs a
   `MojoGen.done` accessor shim, `value_word` via
   `__mojo_gen_value`/`__mojo_gen_retval` by the unit's kind,
   `destroy` via `__mojo_gen_destroy`, `take_exc` via the exc-pending
   globals snapshot at completion. `set_continuation` has no A3
   analogue — the C++ DynAwaiter would need a resume-loop driving mode
   for A3 handles (forwarding wait-descriptors) instead of scheduling.
3. *Result typing*: await-through-value has no static result kind
   (`_result_kind_of` defaults today); composition must carry the
   boxed/tagged word convention for dynamic results end-to-end (the
   `_generator_value_kind` 'w' channel), or restrict (1) to proven
   scalar-kind callees.

Until 1+2 land, the refusal above is the correct behaviour. This doc
stays open for that composition (and round 1's 3 pre-existing full-file
TU errors).

### Verification (this round)

    test_regress_codegen_contextlib_inner_default_backend.py -> 10/10 PASS
      (round-1 pins + returned-closure loud refusals SS/cpp, forward
       bare-await guard, method-produced manager inherited+override
       build+run vs CPython)
    sibling part-tests (decorator_shape, aexit_vararg, param_callee,
      variadic_closure, untyped_manager_dispatch build+RUN,
      async_with_return_runs_aexit, async_with_vararg_aexit) -> all PASS
    test_coro_nested_async_capture.py -> 24/24 PASS
    test_gimple.py            after 486/10 == baseline (round-1 HEAD) 486/10, identical failures
    test_gimple_generator_runner.py
                              after 567/1 (star_args_aexit link, standing on baseline too);
                              baseline 566-567/1-2 (same standing failure + one tmp-dir flake)
    compile_to_gimple(coro.py / emit_methods.py) proxies -> OK, new symbols present
    compile_stdlib.py         after 610 passed FAILED 0 (0 unexpected) == baseline
    build_stdlib_dylib.py     after skips 0 == baseline 0

## 2026-12-12 — default-backend `inner` refusal closed at generation+link (partial; cross-backend await remains)

Re-measured on this tree (`compile_to_gimple_with_cpp`, `do_imports=False`,
CPython 3.14.6 `Lib/contextlib.py`): the `__aexit__` / `_exit_wrapper`
refusals of the 2026-12-05 entry are gone (parts 1-9 of the split doc,
2026-12-07..10). Exactly one function still refused under the DEFAULT
(stack-switch) backend — `inner`, with "`async with` requires compiled
async __aenter__/__aexit__ methods" — while the identical module compiled
under `MOJO_CORO=cpp`. Every part test pins `MOJO_CORO=cpp`, which is why
the default-backend refusal stayed invisible.

### Root cause (two layers, both in the C++ nested-closure path `inner` takes)

1. **Registry gap.** `inner` is a nested `async def` inside a METHOD
   (`AsyncContextDecorator.__call__`); the stack-switch pass never hoists
   those (`_hoist_method_nested_generators` is sync-generators only), so
   `inner` is generated by the C++ nested-closure pass. Its `async with`
   is lowered by `_cpw_async_with`, which resolves `__aenter__`/`__aexit__`
   units by bare name over `_async_api` (dispatching on the manager's
   runtime tag when several distinct units carry the name). Under the
   default backend the protocol methods themselves were lowered by the
   stack-switch pass (`__mgco_*` bases in `_generator_method_api`), so
   `_async_api` held NO `__aenter__` unit at all — measured by logging
   `resolve_async_method_api`: `__aenter__ -> None`, table `None`.
2. **Undeclared capture type.** With (1) bridged, generation succeeded but
   the C++ TU did not compile: `inner`'s captures are `func` (word) and
   `self` (`Deco *` in the reduced repro), and `_gen_cpp_async_unit`
   appended the struct-pointer capture to the signature WITHOUT entering
   `Deco` in `_cpp_param_struct_names`, so the preamble never emitted its
   layout — `g++: 'Deco' has not been declared` in the impl signature and
   closure-env struct (the "'no member named self'" error is cascade).

### Fixes landed

* `mojo/backend_gimple/module_gen.py` (in `gen_module_impl`, before the
  first C++ unit generation): a protocol bridge — for each
  stack-switch-lowered `__aenter__`/`__aexit__` METHOD, also generate its
  C++20-coroutine unit and register it in `_async_api` under pass 2's
  `<Struct>.<name>` keys (one shared unit per defining `FunctionDef`,
  aliased under every owner struct; refusals are recorded and leave no
  arm, never a guessed pick). No-op under `MOJO_CORO=cpp` (the registry
  is empty there).
* `mojo/backend_gimple/cpp_async.py` (`_gen_cpp_async_unit` captures):
  register struct-pointer capture ctypes in `_cpp_param_struct_names`,
  mirroring ordinary struct-pointer parameters.

### Measured

| probe | before | after |
|---|---|---|
| `contextlib.py` (3.14.6), stack-switch | REFUSED `inner` (above) | **COMPILED** ci 383,393 B + cpp 106,221 B |
| `contextlib.py`, cpp | COMPILED ci 359,213 + cpp 122,766 | unchanged |
| reduced real shape (Deco/CM, `inner` only) | REFUSED (stack-switch) | COMPILED; TU `g++ -fsyntax-only` clean; `fire.py build` links and runs |
| full `contextlib.py` cpp TU `g++ -fsyntax-only` | 3 errors (below) | **same 3 errors under cpp-only mode** — pre-existing, bridge adds none |

The 3 pre-existing full-file TU errors (identical on both backends;
generation was always the instrument here, parts 1-9 are compile-only):
`_fix_exception_context` undeclared in `AsyncExitStack.__aexit__`,
that unit's `throw` conversion, and `exc.__cause__` on a `char *` in
`_AsyncGeneratorContextManager.__aexit__`.

### What remains (pre-existing, measured this round, NOT introduced here)

* **Awaiting a returned nested closure from a stack-switch body.**
  Reduced shape through `AsyncContextDecorator.__call__`, awaited from
  `main_async`: the A3 drive loop calls `__mgco_inner_start` — a symbol
  no backend emitted for a method-nested closure — giving either the
  silent stub (`__mgco_inner_start: unavailable in compiled mode`, then
  `0`; CPython prints `42`) or a crash in `__mgco_main_async_body`
  (variadic `inner`). The C++ caller refuses the same shape honestly.
  There is no cross-backend handle composition: A3 handles are
  `MojoGen *` (stack-switch registry), C++ handles are `MojoAsync *`
  (dyn-ops registry), and neither scheduler drives the other's handles.
  This is the 2026-11-19 entry's "first-class async-callable value"
  design decision — still the wall for actually USING
  `AsyncContextDecorator` in a compiled program.
* **Stack-switch `async with` over a method-produced manager** (the same
  dispatch gap on the A3 side): a top-level `async def` doing
  `async with cm._recreate_cm():` crashes (rc 139) and the same statement
  as a method prints `CM.__aenter__: unavailable in compiled mode` and
  exits wrong, silently. `_async_with_check_struct_manager` passes on
  bare method names; the static-type dispatch then finds no unit.

### Verification

    test_regress_codegen_contextlib_inner_default_backend.py -> 4/4 PASS
      (contextlib.py compiles under pinned stack-switch; reduced shape
       compiles + closure factory emitted; reduced shape builds+links+
       runs under stack-switch via fire.py build)
    test_regress_codegen_contextlib_async_decorator_shape.py -> PASS (cpp pin)
    test_regress_codegen_async_aexit_vararg_call.py          -> PASS (cpp pin)
    test_regress_codegen_async_param_callee_star_args.py     -> PASS (cpp pin)
    test_codegen_async_variadic_closure_call.py              -> PASS
    test_regress_codegen_async_with_untyped_manager_dispatch.py -> PASS (cpp pin, build+RUN)
    test_coro_nested_async_capture.py                        -> 24/24 PASS
    compile_to_gimple(module_gen.py) self-host proxy         -> 35,761,255 B, bridge present
    compile_to_gimple(cpp_async.py) self-host proxy          -> 4,619,679 B
    compile_stdlib.py       after: 610 passed, FAILED 0 (0 expected, 0 unexpected)
                            baseline (detached HEAD worktree): identical
    build_stdlib_dylib.py   after: skip count 0; baseline: 0

New regression file:
`test_regress_codegen_contextlib_inner_default_backend.py` — the first
of the inner() family pinned to the DEFAULT backend (its siblings pin
`cpp`, which is exactly how layer 1 stayed hidden). Doc stays open:
generation (and, for the reduced shape, link) of `inner` is closed on
the default backend; running a decorated async function through it
needs the cross-backend awaitable composition above.

**2026-12-05:** the `async with` / `@contextlib.asynccontextmanager` half of
this doc's async wall is the "`async with` is lowered as a sync `with` on the
stack-switch backend" bug (measured: the default backend lowered `async with`
as a sync `with` — `body 0`, exit 0; now fixed, see `coro.py::_eligible_async_gen`). The three functions this doc names (`__aexit__`, `_exit_wrapper`,
`inner`) still refuse; nothing else in this file changed.

## 2026-12-03 (eleventh session) — typing.py's `globalns` wall: a swapped dict local counted as "a proven number"

`Lib/typing.py` stopped at

    parameter 'globalns' of '_eval_type' is passed a container at one call
    site and a str or number at another, and the body uses it as a container

The fix landed in `mojo/middle/resolve_shared.py` — the body of
`GimpleGen._infer_local_var_types`, where the confidence is computed — not in
`emit_calls`/`module_gen` (the other lane's in-flight files) and not in
`emit_resolve`/`gimple_codegen`. Flagged for the lane that owns that pass.

The parameter is a dict at EVERY real call site (`get_type_hints` passes
`base_globals`/`globalns`, and `None`). The "number" evidence is bogus, and it
comes from the mixed-container contract's confidence rule, not from the call
sites.

### Exact site

`_eval_type(t, globalns, localns, type_params)` uses `globalns` as a dict in its
own body (`dict(globalns)`, `globalns[name] = ...`) and passes it recursively
(`_eval_type(a, globalns, ...)`), so the parameter really is a container
(`_inferred_param_types['_eval_type']['globalns'] == 'MojoDict *'`, container
observation from the recursive call). The call it is refused over is
`get_type_hints`'s class branch:

    base_globals, base_locals = base_locals, base_globals     # swap
    ...
    base_globals, base_locals = _add_type_params_to_scope(
        type_params, base_globals, base_locals, True)
    value = _eval_type(value, base_globals, base_locals, ())

### Root cause

`_infer_local_var_types_core` marks a name a PROVEN scalar
(`confident_scalars`) WHILE the scan runs, judging `_is_confident_scalar`
against `gen.var_types` as it is at that statement. For a name whose real kind
is decided later — an unannotated parameter, a local bound from a call, an
unpack target — that entry is the `int64_t` STORAGE DEFAULT, not proof of a
number. In `get_type_hints`, the swap bound `base_globals` from `base_locals`,
whose `var_types` entry was still that default, so `base_globals` was recorded
confident; the mixed-container contract then read
`_eval_type(value, base_globals, ...)` as "a NUMBER passed where a container is
expected" and refused. Measured directly: with the fix disabled,
`_confident_scalar_locals['get_type_hints'] == {'base_globals', 'localns',
'nsobj'}`, and `_param_numeric_obs['_eval_type']` contains `'globalns'`.

`bools`/`1`s are not involved: the false confidence is the scan's own default,
which the same file's `_is_confident_scalar` docstring already says is "the
box, not proof".

### Fix (`mojo/middle/resolve_shared.py`, `_infer_local_var_types_core`)

After the per-name type join, withdraw the confidence from any name whose
bindings include a container — directly (`inferred[name]` holds a
`MojoList */MojoDict */MojoSet *`), or through a plain copy/swap edge
(`alias_src`: `x = y`, `a, b = b, a`, an unpack element), to a fixpoint over the
final join. So `base_globals` (→ `base_locals` → `dict(...)`) is no longer a
"proven number", and the contract stops inventing a mixed call site.

The alias edges are recorded in the assignment branch that already decides the
confidence, one `setdefault` per IdentExpr source; the filter is a short
explicit loop (no comprehensions or `next()`, per this file's self-hosting
rules).

A container-bound name that ALSO has a DIRECT scalar binding (a literal or
arithmetic, recorded in `_direct_scalar`, inherited through the alias edges)
stays confident: `x = 3` beside `x = [1, 2]` really is a number at one of its
call sites, which is the mixed case the refusal exists for. Only a name whose
whole claim rests on another name's DEFAULT is withdrawn — the exact shape
`base_globals` has.

**Blast radius is one consumer**: `_confident_scalar_locals` is read only by
`module_gen`'s `_gmh_is_noncontainer_arg` (the mixed-container contract), so
this can only take away that contract's NUMBER evidence for a name bound from a
container. No declaration, no C type and no emitted code changes. The contract's
negative control (`PROVEN_INT_BESIDE_LIST`, a literal `n = 3` beside a list)
still refuses.

(While there: the assignment branch carried the same
`if _is_confident_scalar(...): confident_scalars.add(vname)` block twice,
verbatim — a no-op on a set; the duplicate is gone.)

### Measured

| | before | after |
|---|---|---|
| `typing.py` (`compile_to_gimple_with_cpp`, `do_imports=False`) | refused: the `globalns` message | compiles past it; next wall below |
| the reduced shape (`_add_type_params_to_scope` + the swap + recursive `_eval_type`), compiled and RUN | refused, same message | compiles and prints CPython's `3` |

**Next wall for typing.py — runtime class creation**

    cannot compile module: type.__new__(metacls, name, bases, namespace)
    creates a class at run time, which the compiled path models only for
    metacls `type`, a literal, dict-variable or dict-call-result namespace and
    tuple/list bases (bug:CODEGEN_enum_runtime_class_creation)

at `Lib/typing.py:3110`:

    _NamedTuple = type.__new__(NamedTupleMeta, 'NamedTuple', (), {})

That is the metaclass-variable arm of the documented
`CODEGEN_enum_runtime_class_creation` feature (the `type`-metaclass arm is
implemented; `NamedTupleMeta`/`_TypedDictMeta` at 3162/3360 are not), i.e. a
runtime class factory that takes a metaclass VALUE — a real feature, not a
coercion bug.

### Verification

    test_gimple.py                                   -> 481 passed / 1 failed (standing)
    test_link_mode.py                                -> 57 passed / 0 failed
    test_gimple_generator_runner.py                  -> 503 passed / 11 failed (the
                                                        same 11 pre-existing rows:
                                                        nine `unknown type name
                                                        'MojoGenerator'`, plus
                                                        `scan_opcodes_nested_tuple_slot`
                                                        and
                                                        `generator_self_recursive_through_a_path_join`)
    test_codegen_container_param_unknown_arg.py      -> PASS (5 cases, both modes)
    test_import_missing_module_diagnostic.py         -> all tests passed
    test_ambiguous_import_diagnostic.py              -> all tests passed
    py_compile resolve_shared.py + both test files   -> OK
    self-host proxy compile of resolve_shared.py     -> 1,519,277 B, `_alias_src` present

New cases:
* `test_gimple_runner.py::test_swapped_container_local_beside_a_container_parameter_matches_cpython`
  — the reduced shape, compiled and RUN against CPython.
* `test_codegen_container_param_unknown_arg.py::test_a_swapped_container_local_is_not_a_number_observation`
  — the same source in both compile modes (it is that contract's own test
  file), beside the still-refused `PROVEN_INT_BESIDE_LIST` control.

**Unrelated gap found while reducing** (reported, not fixed): a function
returning a tuple whose second element is a dict mangles it —
`def _eval(t, g): return (t, g)` with `g={'w': 2}` prints `(2, [0])` where
CPython prints `(2, {'w': 2})`, on this tree and independent of this change.
It is why the reduced runnable fixture returns a scalar instead of that pair.

## 2026-12-03 (tenth session) — pkgutil's `str + "Ex"` renderer crash: an `Ex` in a text slot, and the raw `(obj)[i]` under it

`Lib/pkgutil.py` used to die inside the C++ companion renderer:

    File "mojo/ir/instr.py", line 104, in show
        return '(' + self.a.show() + ')'
    TypeError: can only concatenate str (not "Ex") to str

Found by instrumenting `Ex` itself: a `kind='str'` operand whose `.text` was an
`Ex` object. `mojo/ir/instr.py`'s `ex_text(text)` builds exactly that
(`Ex('str')` + `text`), and its contract is C TEXT. The producer was
`cpp_core._cpx_subscript_expr`'s generic fallback:

    e_ix = Ex('index')
    e_ix.a = _paren_ex(ex_text(obj))
    e_ix.b = ex_text(idx)
    return ex_text(e_ix)          # an Ex wrapped in a TEXT slot

The subscript in pkgutil is
`zipimport._zip_directory_cache[importer.archive]`, inside the compiled
generator `iter_zipimport_modules`: `e.obj` is a `MemberExpr`, which the
function's earlier arms (identifier / literal / call-result bases) do not
handle, so it reached the fallback. Nothing is wrong with the `index` Ex — it
just must be RETURNED, not wrapped.

**Two defects, both in `cpp_core.py`:**

1. `return e_ix` instead of `return ex_text(e_ix)`. That alone removes the
   crash; the renderer then had nothing to print for a `MojoList *`/`MojoDict *`
   field, because the fallback's own spelling is a raw C++ `(obj)[i]` — invalid
   for both containers (neither overloads `operator[]`) and a plain `char` for a
   `char *` field, where Python's `s[i]` is a 1-char string.
2. A **typed arm for a field/attribute base**, before that fallback: resolve the
   base's declared C type with `cpp_core._cpp_receiver_ctype` (the existing
   single answer for `self.<field>`, `<local>.<field>`, `cls.<attr>` and
   `ClassName.<attr>`) and route to the same runtime read the identifier arm
   already uses — `mojo_char_at_str_cp` for a `char *` field, `mojo_list_get_int`
   for a `MojoList *` field, `mojo_dict_get_int` for a `MojoDict *` field (with
   `_cpp_dict_key_expr`, so a str key stays a str key). The str-key refusal
   keeps firing first for every non-dict subject, exactly as before.

**Measured**

| | before | after |
|---|---|---|
| `pkgutil.py` compile | `TypeError: can only concatenate str (not "Ex") to str` | gets past the renderer; refused only by `walk_packages` |
| the same shape compiled with the C++ backend and RUN (`yield c.name[c.k]`, `name="abcdef"`, `k=1`) | render crash | prints `b`, CPython's answer |

**Next wall for pkgutil — `__import__` in a compiled generator.** With the
renderer fixed, the whole module has exactly one refusal left:

    Unsupported shape(s): walk_packages: a call to unresolved callee
    '__import__(...)' is not supported in a compiled generator/coroutine body

`Lib/pkgutil.py:76`'s `walk_packages` does `__import__(info.name)` in its
`yield` loop. This is a real gap, not a coroutine-path detail: the plain GIMPLE
path's own `__import__` lowering (`emit_calls._lower_builtin_import`) is a
STUB — it lowers the arguments and returns `0 /* __import__ stubbed */`, so the
same program would call address 0. A dynamic import that returns the module
word (then `sys.modules`/`getattr` on it) is the feature that closes this rung;
the coroutine emitter would need the same runtime call the plain path grows,
spelled in `_cpp_expr`.

**Regression case** (`test_gimple_generator_runner.py`,
`run_cpp_member_subscript_tests`): a str-field subscript inside a generator,
compiled with `coro.pinned('cpp')` (the C++ backend escape hatch) and RUN
against CPython. It fails at render before this round and at `g++`
(`char` into a `yield_value(char *)` slot) with only the `Ex` half.

**Verification:** `test_gimple.py` 481/1 (standing `kinds_marker…`);
`test_gimple_generator_runner.py` **503 passed / 11 failed** — the round-20
baseline was 502/11 with the SAME eleven pre-existing failures (nine `unknown
type name 'MojoGenerator'`, plus `scan_opcodes_nested_tuple_slot` and
`generator_self_recursive_through_a_path_join`), and the +1 is this round's new
case, so nothing regressed; import diagnostics 15/15 and 8/8; `py_compile` OK.

## 2026-12-03 (ninth session) — the c-analyzer corpus's last gcc diagnostic is GONE; the wall that remains is LINK time

Round 20 of `COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main.md` ended with one
real gcc diagnostic in the fresh corpus:

    cpython/__main__.py:227:1: error: invalid operand in unary operation
        _t10 = (int64_t)_funcptr__parse_files;

`-fgimple -x c` (the flags `fire.py`'s `build` uses) rejects a cast whose
operand is a file-scope VAR_DECL. Two spellings of the same defect existed in
that build's 13 MB `.ci` (`_funcptr__parse_files`, `_funcptr_get_preprocessor`).

**Where it actually was.** Not `emit_exprs`: the value comes from
`_default_expr_to_pair` — a callable DEFAULT (`parse_files=_parse_files`, a
generator; `_get_preprocessor` likewise) — which answers with
`_callable_value_symbol`'s bare `static void * _funcptr_<sym>` spelling. The
call that carries it has a `**dict` spread, so `_try_lower_call_with_dict_spreads`
pads the unbound slot from the default and cast it directly:

    _dcv = gen._cast('int64_t', _dcv)          # _dcv == '_funcptr__parse_files'

**The fix** (`emit_calls._raw_gimple_operand`, used at both padding sites —
`_try_lower_call_with_dict_spreads`'s word slot and its explicit-kwarg store):
load the value into a local of its OWN type first, then cast, which is exactly
the step `emit_exprs._note_func_value` documents (`_ensure_local` + `_cast_into`
are the two halves; here `gen._cast('int64_t', gen._ensure_local(ct, val))`).

    _t9  = _funcptr__parse_files;      /* void * local: a legal assignment */
    _t10 = (int64_t)_t9;               /* register operand: a legal cast  */

A local, a literal and a call result pass through `_ensure_local` unchanged, so
this adds a temp only where raw GIMPLE demands one, and the litmus is general:
it is the same restriction that forced `_note_func_value`'s own temps and
`_callable_value_symbol`'s variadic arm.

**Measured (fresh corpus, this tree).**

| build | before | after |
|---|---|---|
| `fire.py build .tmp/ca/c-analyzer.py` | 1 gcc diagnostic, never reached the linker | **0 gcc diagnostics**; compile+assemble OK; **link fails**: 7 undefined symbols |
| the two `(int64_t)_funcptr_` statements in the emitted `.ci` | 2 | **0** |
| `fire.py build .tmp/ca/c_analyzer/__main__.py` | — | build succeeds (one internal link retry then `Built:`), 2.0 MB binary |

**The true remaining wall is now LINK-time, not codegen.** The `c-analyzer.py`
closure declares seven functions it never defines:

    _Analysis_from_results          (c_analyzer/_analyzer.py)
    _SystemType___init__            (c_parser/info.py)
    __parser_parse_files_d6bd19     (cpython/_parser.py)
    _analyze_816ff1                 (c_analyzer/analyze.py)
    _check_all_37bd8e               (c_analyzer/__main__.py)
    _get_preprocessor_57bf70        (c_parser/preprocessor/__main__.py)
    _parse_file_736984              (c_parser/__main__.py)

They are the functions of modules that fell back to INTERPRETED execution; the
one the build logs is `._parser`:

    # ERROR: compiling imported module '._parser' … unexpected keyword argument
    'match_kind' in call to '_parse_files' with **dict spread

so their bodies are interpreted at run time while the emitted TU still calls
their C symbols by name. That is the c-analyzer lane's module-closure/fallback
work, not a codegen operand problem (and `c_analyzer/__main__.py`, whose
closure does not include `cpython/`, builds and produces a binary — it raises
`IndexError: list index out of range` at `--help` instead, a separate rung).

**Regression case** (`test_gimple_runner.py`, compiled and RUN against CPython):
`test_function_value_as_dict_value_and_call_argument_matches_cpython` — a
function used as a dict value, in a list, and passed as a call argument.

**Verification:** `test_gimple.py` 481 passed / 1 failed (the standing
`kinds_marker_does_not_leak_into_a_later_function`); both runner cases PASS;
import diagnostics 15/15 and 8/8; `py_compile` OK.

## 2026-12-03 (eighth session) — the module-level-block refusal is lifted for the attribute-only identity decorator (signal.py compiles)

The seventh session measured that signal.py was refused by exactly one
condition, in `module_gen._gmi_decorator_pass`:

    decorator '_wraps' on 'pthread_sigmask' is inside a module-level block,
    which the compiled path cannot rebind yet

and that the `_wraps` body itself now works (`wrapper.__doc__ = wrapped.__doc__`
reads a function value's attributes). This round lifts the refusal for the shape
that is proven safe and keeps it for every other one.

### The rule: identity is a semantic property, not a spelling

A rebinding inside a module-level block is only a risk when the decorator hands
back a DIFFERENT callable: then a call site observes the undecorated function if
the statement is dropped, and a changed one if it is kept. So the lift is gated
on the decorator being an **attribute-only identity**: it writes attributes on
its parameter and returns that same parameter. `functools.wraps` is exactly
this, and signal.py's `_wraps` is `functools.wraps` minus `__wrapped__`:

    def _wraps(wrapped):
        def decorator(wrapper):
            wrapper.__doc__ = wrapped.__doc__
            return wrapper
        return decorator

Two static predicates in `module_gen.py`, next to `_gmi_decorator_head`:

* `_gmh_attr_only_identity_param(fn)` — a `def` whose body is only
  `param.attr = <any expr>` statements, `pass`, and one `return param`, and
  returns that parameter's name; '' otherwise. Any other statement kind
  (including a docstring, which is a statement) → ''.
* `_gmi_decorator_is_attr_identity(gen, dec, scope)` — for `@deco`, `deco`
  itself must satisfy the above; for `@deco(x)`, `deco`'s body must be exactly
  one nested `def` plus `return <that def>`, and the nested def must satisfy the
  above. The RHS of the attribute stores is not inspected: only metadata can
  change, never what a call does.

`_gmi_decorator_pass` then `continue`s instead of raising when both
`isinstance(_rb_d, FunctionDef)` and the predicate hold; the rebinding statement
is still emitted in the block (the sixth session's `_gmh_drop_defs` is what
keeps the block, rather than replacing it with the promoted defs). Struct
decorators never take this path.

Because the parameter is returned unchanged, the lift cannot change behaviour
even where the *attributes* are lost: a nested `def` read through a global is a
fresh `MojoBoundMethod` per materialization (the seventh session's
closure-identity boundary), so `wrapper.__doc__` may miss — the call result is
unaffected. The refused half of the pair (`twice`, which returns a new
function) is still refused, and still pinned by
`test_gimple.py::decorator_in_a_module_level_block_is_refused` (its comment now
says *why* it is refused: the decorator returns a different callable, not the
old "the global machinery only sees top-level bindings").

### Measured

The allowed shape, two block-decorated wrapper defs, compiled and RUN:

    def _wraps(wrapped):
        def decorator(wrapper):
            wrapper.__doc__ = wrapped.__doc__
            return wrapper
        return decorator

    if True:
        @_wraps(base)
        def wrapped(x):     return x * 2
        @_wraps(base)
        def wrapped2(x):    return x + 100

CPython `6` / `104`; compiled `6` / `104`. The still-refused shape:

    def twice(f):
        def wrap(x):
            return f(x) * 2
        return wrap
    if True:
        @twice
        def step(x): return x + 1

→ `RuntimeError: decorator 'twice' on 'step' is inside a module-level block …`,
unchanged.

### signal.py: compiles; its ENTRY build is blocked by the import closure

* **Module compile**: `compile_to_gimple_with_cpp(signal.py, do_imports=False)`
  → COMPILED, 82,231 bytes of `.ci`, no refusal (before this round it raised at
  the first block-decorated wrapper).
* **As an import**, with `sys.path` NOT containing a CPython `Lib/`: the
  compiler does not resolve `signal` at all (no candidate path), so the module
  is a stub and the first real call raises `NotImplementedError:
  signal.getsignal: module 'signal' is not compiled into this binary`
  (`signal.SIGINT` still prints `2` — a compile-time constant lookup).
* **With `Lib/` on `sys.path`** (entry text does
  `sys.path.insert(0, '<3.14 Lib>')`) and **as the entry file**
  (`fire.py build -o … Lib/signal.py`): both compile the whole import closure
  and were **stopped at the 1500 s timeout** with 93 / 87
  `# ERROR: compiling imported module` lines — `re`, `typing`, `random`,
  `email.*`, `tarfile`, `runpy`, … — i.e. the pre-existing, independently
  documented walls (`_compile`'s container/str param, `_eval_type`'s
  `globalns`, email's runtime `type()` class creation, `MojoBytes *` ->
  `MojoList *` in tarfile, …), preceded by a `g++` companion rejection
  (`Popen*` -> `int`, `int64_t` -> `char*`, `.remove` on an `int64_t`) and no
  binary. **None of those is signal.py's body**: the `_wraps` shape it needs is
  the one measured green above, and the module compiles on its own.

So the decorator wall in this doc is closed for signal; what remains for a
runnable `signal` binary is the import closure of `enum`/`_signal`, which are
separate open docs, not this one.

### Verification

    python3 test_gimple.py                              -> 481 passed, 1 failed (standing)
    runner: block `_wraps` shape, compiled+RUN           -> PASS
    runner: functools.wraps shape, compiled+RUN          -> PASS
    test_import_missing_module_diagnostic.py            -> all tests passed
    test_ambiguous_import_diagnostic.py                 -> all tests passed
    py_compile module_gen.py + both test files          -> OK

New regression case
`test_gimple_runner.py::test_wraps_style_decorator_inside_a_module_level_block_matches_cpython`
compiles and RUNS the allowed shape against CPython (two wrappers, so the
per-def rebinding is exercised twice).

## 2026-12-03 (seventh session) — function-value attributes: the runtime table landed, and the boundary is closure IDENTITY

The sixth session's plan step 1/2, as far as the shape allows. What `_wraps`
needs is `wrapper.__doc__ = wrapped.__doc__` on a function VALUE; a compiled
function used as a value is an `int64_t` C-function address with no heap
object, so the read raised `AttributeError: __doc__` at module init.

### Landed

**1. Runtime (`runtime/fire_runtime.c/.h`) — a noted function word's
attributes.** `mojo_func_note(fn, name)` records a word as a FUNCTION value in
a small table (`"%p" -> source name`; the name pointer is an interned string
literal in the producing TU, so the note allocates nothing, and a function is
immortal so an entry never needs removal). `mojo_obj_getattr` then answers
CPython's defaults for a NOTED word — `__doc__`/`__module__` None,
`__name__`/`__qualname__` the noted name, `__dict__` a fresh empty dict — in
ONE line, placed *after* the existing dynamic-attribute table so a value
`functools.wraps` actually set wins. **Storage** is that same per-word table
(`mojo_setattr` already accepts any receiver), so no second store exists. A
word that was never noted keeps the old behaviour exactly: a miss still raises
`AttributeError` (nothing was widened to "any pointer has attributes").

**2. Codegen (`emit_exprs._note_func_value`).** `mojo_func_note(word, "<source
name>")` is emitted where the codegen materializes a function value — the
`_callable_value_symbol` arm of `_lower_IdentExpr` (a def name used as a value),
which is exactly what a decorator call passes. Both operands go through real
tempos (`_ensure_local` + `_cast_into`): `-fgimple` rejects a cast whose operand
is a GLOBAL DECL (`_t5 = (int64_t) _funcptr_x;` → "invalid operand in unary
operation") and a global decl as a call operand (`mojo_func_note(..., _slit_N)`
→ "invalid argument to gimple call"). Measured both ways before the fix; both
now emit `mojo_func_note (_t6, _t7)`.

**3. `rt_sigs.py` regenerated** (`tools/gen_rt_sigs.py`: 1144 signatures, the 3
new ones) and **the runtime census refreshed** with
`test_runtime_header_scan.py --fix`: FORMAL.md, formal/model/builtins.py,
formal/build.py, build_stdlib_dylib.py, test_runtime_header_scan.py — total
1068 → 1071, `fire_runtime.h` 958 → 961, word 515 → 518, word_pct 48.2 → 48.4,
export_gap 88 → 91, `fire_runtime_c_kb` 970 → 974. **84/84 checks pass.**

While there: the census test also requires `mojo_raise_attribute_error` to
appear inside the first 1200 bytes of `mojo_obj_getattr`'s body, and the new
line pushed it out — the `MOJO_ATTR_DBG` diagnostic is now
`_mojo_getattr_debug_miss`, a helper above the function, so the body is short
again (and the check passes for the right reason, not by widening its window).

### Measured

| probe | CPython | compiled |
|---|---|---|
| the requested `functools.wraps` shape (`*a, **k` forwarding, `wrapper.__name__ = f.__name__`, `wrapper.__doc__ = f.__doc__`, `@deco def g`) | `3` / `base` / `True` / `11` | identical |
| signal's own `_wraps` body (`wrapper.__doc__ = wrapped.__doc__`, `@_wraps(base) def wrapped`) at top level | `6` / `True` | identical |
| `print(g.__name__)` AFTER the rebinding (`g` = the decorator's returned wrapper) | `g` | **`AttributeError: __name__`** — the boundary below |

### The boundary: closure identity, not the attribute table

The wrapper is a nested `def`, and this codegen materializes it as a **fresh
`MojoBoundMethod` every time it is read** (`emit_exprs._closure_value` calls
`mojo_bound_method_new(fp, env)` per materialization). So the object
`wrapper.__name__ = ...` was set on inside the decorator is not the object the
rebound global holds: the store lands in the per-word table under the first
pointer, and the read sees a different one → miss → AttributeError. In CPython
the nested `def` creates ONE function object per execution of the enclosing
function, so `g.__name__` is `g` (or, under `wraps`, the wrapped function's
name).

Fixing it needs stable one-object-per-def-execution identity, which is a
**per-object identity model**, not more attribute storage:
* an identity slot on the closure environment struct (one field per nested def,
  filled on first materialization) — the environment structs are emitted in
  `module_gen`/`emit_infra`, outside this round's files; or
* a runtime cache keyed by `(fn, env)` returning one object — which brings an
  env-lifetime hazard (envs are heap-allocated per closure creation and never
  freed in this runtime, so a cache would pin them; if that ever changes, a
  stale bound method would be a use-after-free).

This round stops here, as its own boundary clause allows: the runtime table and
the `__doc__`/`__name__` special case are in, and the *decorator itself*
(reads + stores + call) works.

### `signal.py`: still refused, and now for ONE reason outside this round's files

    decorator '_wraps' on 'pthread_sigmask' is inside a module-level block,
    which the compiled path cannot rebind yet   (module_gen._gmi_decorator_pass)

`module_gen` belongs to the other lane this round. With the refusal lifted the
rebinding is already emitted correctly (sixth session's `_gmh_drop_defs`), and
the `_wraps` body itself now runs (measured above with signal's exact
`_wraps`), so the remaining work for signal is: lift that one refusal condition
and verify `signal.py` compiles and initialises. Its block-decorated wrappers
(`pthread_sigmask`, `sigpending`, `sigwait`, `valid_signals`) are
`_wraps`-only, which is exactly the shape measured green here — except that
they are *inside a block*, so the closure-identity boundary above applies to
`signal.pthread_sigmask.__name__` reads (nothing in signal.py reads them).

### Verification (this tree, this session)

    python3 -m py_compile runtime-adjacent backends + test_gimple_runner.py -> OK
    gcc -fsyntax-only -Iruntime runtime/fire_runtime.c                     -> OK
    python3 test_runtime_header_scan.py                                    -> 84 passed, 0 failed
    python3 test_gimple.py                          -> 481 passed, 1 failed
    python3 test_import_missing_module_diagnostic.py-> all tests passed (15)
    python3 test_ambiguous_import_diagnostic.py     -> all tests passed (8)
    test_functools_wraps_shape_reads_function_attributes_matches_cpython() -> PASS
    compile_to_gimple(<emit_exprs.py>)(self-host proxy) -> 7,670,907 B, `_note_func_value` present

New regression case:
`test_gimple_runner.py::test_functools_wraps_shape_reads_function_attributes_matches_cpython`
— the `functools.wraps` body, a `*a, **k` forwarding wrapper called through the
rebound global, and `base.__name__` / `base.__doc__` read directly, compiled and
RUN against CPython. `g.__name__` after the rebinding is deliberately not
asserted (the boundary above).

## 2026-12-03 (sixth session) — `signal`'s `_wraps` wall: the SILENT half was a real bug (fixed); the rest is function-value attributes (refused again, tree green)

`signal.py` stops at `module_gen.py`'s decorator pass:

    decorator '_wraps' on 'pthread_sigmask' is inside a module-level block,
    which the compiled path cannot rebind yet; it would silently call the
    undecorated function (see COMPILE_FAIL_decorator_application_dropped)

signal.py:68-74 is `if 'pthread_sigmask' in _globals:` / `@_wraps(_signal.pthread_sigmask)`
/ `def pthread_sigmask(...)`. Investigated end to end; the outcome is one
real silent-miscompile fix (landed) and one feature that is bigger than this
round (signal stays refused).

### What the investigation established

1. **The decorator machinery is already supported.** `_wraps` is a factory
   returning a nested `decorator` closure; the compiled path emits the env
   struct (`_wraps_decorator_env`), the bound method and `_wraps_decorator`
   itself. Nothing about "decorator with a closure" is missing.
2. **The silent half was the module-level conditional-def promotion.** For a
   module-level `if`/`for`/`with`/`try` block, `module_gen` promotes the
   `def`s inside it to module functions and then did
   `if _promoted: _replaced.extend(_promoted)` — i.e. it REPLACED the block.
   Every other statement of the block was dropped:
   * a decorated def's rebinding `f = deco(f__undecorated)` (so `f` kept the
     unresolved-name stub: measured `g: unavailable in compiled mode`, exit 0);
   * any plain statement after a promoted def: measured
     `if True: def h(); z = 5` → `z` was never stored, `print(z)` read the
     undeclared-name placeholder and printed `0` where CPython prints `5`.
   `_gmh_drop_defs` now removes only the promoted defs from a COPY of the
   block, so the rest of it still runs. Pinned by
   `test_gimple_runner.py::test_statement_after_a_promoted_def_in_module_block_matches_cpython`
   (compiled and RUN against CPython).
3. **The remaining half is a feature, not a small fix: function-value
   attributes.** With the block kept, a decorated def in a block compiles and
   the rebinding runs — but `_wraps`'s body is
   `wrapper.__doc__ = wrapped.__doc__`, and a function value on the compiled
   path is an `int64_t` word with no attribute store: measured
   `Unhandled exception: AttributeError: __doc__`, exit 1, at module init.
   `emit_infra`'s `_func_attrs` models `f.attr = v` only for a STATICALLY
   NAMED function (`f` a literal name), never for a function passed as a
   parameter, which is exactly what a decorator receives. So signal's four
   block-decorated wrappers (`pthread_sigmask`, `sigpending`, `sigwait`,
   `valid_signals`) would compile and then abort the module.

So the refusal is CORRECT today, and the c-analyzer gate's
`decorator_in_a_module_level_block_is_refused` (test_gimple.py) pins it. It was
restored verbatim (functions AND classes, the original predicate) after the
experiment; no probe-only disable (`if False and ...`) remains in the tree.

**Plan for signal, when the feature is wanted** (the raise site is
`module_gen._gmi_decorator_pass`'s `at_module` refusal, the fix site is not):

1. function-value attribute storage: a runtime table keyed by the function
   word (`mojo_func_setattr`/`mojo_func_getattr` next to `_func_attrs`), and
   lower `f.attr = v` / `f.attr` on a NON-static receiver through it;
2. then lift the `at_module` refusal for FunctionDefs — the rebinding inside
   the block is already emitted correctly (`_gmh_drop_defs`);
3. `emit_calls`'s call of a rebound global already goes through the global
   function-value machinery (`_global_func_value_names`), which the decorator
   pass sets for `at_module` block recursion too.

### Also landed: `typing.py`'s crash (`'StructDef' object has no attribute 'body'`)

`module_gen._gmi_refuse_scalar_decorator_rebind` read `_rd_target.body` after
looking the decorator head up in a scope that holds StructDefs as well as
FunctionDefs (a class is a callable decorator). typing.py decorates classes, so
the pass crashed with an `AttributeError` inside the compiler. Guarded: a
non-FunctionDef target is skipped (a class returns the class, which is
callable, so the scalar-rebind refusal cannot apply). `typing.py` now reaches
its next wall — `_gmh_refuse_mixed_container_params`: `parameter 'globalns' of
'_eval_type' is passed a container at one call site and a str or number at
another` (an inference question, not a crash).

### Measured

| probe | before | after |
|---|---|---|
| `if True: def h(); z = 5` + `print(z)` | `0` (statement dropped) | `5` |
| decorated def in a module-level block | refused | still refused (feature, see above) |
| the same program with the refusal lifted | `g: unavailable in compiled mode`, exit 0 | rebinding emitted; `AttributeError: __doc__` at run time for `_wraps` |
| `typing.py` | crashed (`AttributeError: 'StructDef' object has no attribute 'body'`) | reaches `globalns` mixed-container refusal |
| `signal.py` | refused (`_wraps`) | refused (`_wraps`) — unchanged, by design |
| `platform.py`, `ssl.py`, `statistics.py`, `pprint.py` | COMPILED | unchanged |

`fire.py build Lib/pprint.py`: 94 `# ERROR` lines over the same 21 modules
(86/92/94 across sessions; the module set does not change), still past a
1500 s `timeout`, no binary.

### Verification (this tree, this session)

    python3 -m py_compile mojo/backend_gimple/module_gen.py test_gimple_runner.py -> OK
    python3 test_gimple.py                          -> 481 passed, 1 failed
    python3 test_import_missing_module_diagnostic.py-> all tests passed (15)
    python3 test_ambiguous_import_diagnostic.py     -> all tests passed (8)
    test_statement_after_a_promoted_def_in_module_block_matches_cpython() -> PASS
    test_gimple.py::decorator_in_a_module_level_block_is_refused -> PASS (restored)

The one `test_gimple` failure is the standing
`kinds_marker_does_not_leak_into_a_later_function`.

## 2026-12-03 (fifth session) — a namedtuple's COMPUTED field list; `inspect.py` reaches `f_locals`

Started from the fourth session's remaining-wall list. Every candidate was
measured with a targeted compile, and its raise site recorded first:

| module | refusal | raise site | in this round's file set? |
|---|---|---|---|
| `signal.py` | module-level `_wraps` decorator | `module_gen.py:5422` | **no** (other lane) |
| `typing.py` | `'StructDef' object has no attribute 'body'` | `module_gen.py:5626` | **no** |
| `tarfile.py`, `http/server.py` | `MojoBytes *` → `MojoList *` | `emit_resolve.py:3190` | **no** |
| `pkgutil.py` | `can only concatenate str (not "Ex") to str` | `cpp_core.py` → `ir/instr.py` | **no** (the cpp companion renderer) |
| `inspect.py` | `namedtuple(...)` refused | `emit_calls.py:6781` | yes — root cause is the DESUGAR |
| `bdb.py` | frame attribute `f_locals` | `emit_exprs.py:2402` | yes, but it is a whole feature |

So the one tractable codegen bug in scope was `inspect.py`'s.

### The wall: a namedtuple spec built at "run time"

    _FrameInfo = namedtuple('_FrameInfo', ('frame',) + Traceback._fields)   # inspect.py:1616

`fire_compiler.desugar_namedtuples` accepted only a LITERAL field spec, so this
assignment stayed a `namedtuple(...)` call, which `emit_calls` refuses by name
(the blanket refusal). `Traceback` is not a namedtuple itself: it is a
`class Traceback(_Traceback)` SUBCLASS of one (`_Traceback`, line 1543), so the
field list comes from the base class.

### The fix (`fire_compiler.py`, the desugar)

* `_nt_spec_names(node, known_fields)` resolves a spec expression to its field
  names: the literal spellings (string / list / tuple of strings), a `+`
  concatenation (nested included), and `X._fields` of a namedtuple THIS module
  has already lowered — CPython's `_fields` IS that tuple, so this is the
  value, not a guess.
* `desugar_namedtuples` runs one pre-pass, in source order, that REWRITES such
  a spec argument into the literal tuple it denotes, recording each lowered
  namedtuple's fields; a `class Y(X)` whose single base is a known namedtuple
  inherits its fields (a tuple subclass cannot add slots — inspect's
  `Traceback`). Rewriting (not just resolving) is what keeps the tuple-op scan
  clean: a `_fields` read left in the tree is refused, because the lowered
  class has named fields and no tuple protocol.
* Anything that does not resolve is left alone and still refused by name —
  never guessed.

### Measured

| probe | before | after |
|---|---|---|
| `Ext = namedtuple('Ext', ('first',) + Base._fields + ('last',))` | REFUSED | `Ext(first=1, a=2, b=3, last=4)` |
| `Alias = namedtuple('Alias', Sub._fields)` where `class Sub(Base)` | REFUSED | `5 6` |
| `inspect.py` ENTRY | REFUSED (`namedtuple(...)`) | namedtuple wall GONE; now `frame attribute f_locals` |
| `platform.py`, `ssl.py`, `statistics.py`, `pydoc.py`, `re/__init__.py` | COMPILED | unchanged |

`fire.py build Lib/pprint.py`: 92 `# ERROR` lines over the SAME 21 modules as
the fourth session's run (`86` lines then; the count moves with per-parent
retry counts, the module set does not), and `inspect`'s line changed from
`cannot compile namedtuple(...) here` to `frame attribute f_locals is not
modelled` — the computed-spec wall is gone, the next one is shared with `bdb`.
Still exceeds a 1500 s `timeout` and produces no binary.

### The next wall, now shared by TWO modules

`inspect.py` and `bdb.py` both stop at

    cannot compile module: frame attribute `f_locals` is not modelled on the
    compiled path (CODEGEN_frame_f_locals_and_settrace)

`emit_exprs._lower_MemberExpr` refuses it deliberately: compiled C locals have
no runtime names or addresses, so a frame's locals dict needs a real model
(a synthesized per-frame name->value table populated at the `_getframe` site,
plus `f_settrace`/`f_trace`). That is the feature doc
`CODEGEN_frame_f_locals_and_settrace` names, not a small bug; the other frame
attributes are already served (`mojo_frame_get_attr`).

### Remaining walls

| module | first refusal | owner |
|---|---|---|
| `inspect.py`, `bdb.py` | frame `f_locals` | feature (`CODEGEN_frame_f_locals_and_settrace`) |
| `signal.py` | module-level `_wraps` | `module_gen` |
| `typing.py` | `StructDef.body` | `module_gen` |
| `tarfile.py`, `http/server.py` | `MojoBytes *`→`MojoList *` | `emit_resolve` |
| `pkgutil.py` | IR render crash (`Ex` in a text slot) | `cpp_core` |
| `pdb.py` / `traceback.py` | async / generators | the async/generator work |
| `random`, `runpy`, `test.support`, `email.*` | as listed | mixed |

### Verification (this tree, this session)

    python3 -m py_compile fire_compiler.py test_gimple_runner.py -> OK
    python3 test_gimple.py                          -> 481 passed, 1 failed
    python3 test_import_missing_module_diagnostic.py-> all tests passed (15)
    python3 test_ambiguous_import_diagnostic.py     -> all tests passed (8)
    test_namedtuple_computed_field_list_matches_cpython() -> PASS
    compile_to_gimple(<fire_compiler.py>)(self-host proxy) -> 4,502,533 B,
        `_nt_spec_names` / `_nt_spec_literal` present

The one `test_gimple` failure is the standing
`kinds_marker_does_not_leak_into_a_later_function`.

New regression case:
`test_gimple_runner.py::test_namedtuple_computed_field_list_matches_cpython`
— `('first',) + Base._fields + ('last',)`, a namedtuple SUBCLASS's `_fields`
used as another spec (`Alias = namedtuple('Alias', Sub._fields)`), the
subclass's own attribute access, and the computed namedtuple unpacked — all
compiled and RUN against CPython.

## 2026-12-03 (fourth session) — namedtuple UNPACKING reads fields; `platform.py` compiles

The third session's next wall. One helper in `emit_stmts.py`, plus the
desugar's unpacking refusal lifted.

### The wall

    system, release, model, is_simulator = IOSVersionInfo(*result)   # platform.py:537
    system, release, _, _ = ios_ver()                               # platform.py:1074

The lowered namedtuple class has named fields and no tuple protocol, so BOTH
the desugar (`_namedtuple_tuple_use`) and the codegen
(`_refuse_namedtuple_tuple_use`) refused every unpack by name. The second
line is the harder half: the value is a CALL, and `ios_ver` merely RETURNS the
namedtuple — no name tracking at the desugar can see through a return type,
while the codegen can (the call's static type is `IOSVersionInfo *`).

### The fix

`emit_stmts._unpack_namedtuple_fields(gen, vtype, v, targets)`, called from
`_gen_stmt_AssignStmt`'s single-iterable unpack path before the refusal:

* keyed on the value's STATIC C TYPE (`vtype` in `gen._namedtuple_class_names`),
  so it reaches a namedtuple returned by a call as well;
* reads the class's fields in declaration order
  (`gen.struct_field_types[<class>]`, skipping a synthesized
  `__mojo_type_id`), one `gen._copy` + `gen._assign_target` per target, so each
  target gets the field's real C type (no `mojo_list_get_*` slot guessing);
* a target count that differs from the field count raises CPython's own
  ValueError text, at that statement, so an enclosing `except ValueError:`
  catches it. `_raise_unpack_value_error` emits the same sequence a program's
  own `raise ValueError("...")` lowers to, because the runtime's
  `mojo_raise_unpack_error` prefixes the message with `"ValueError: "` —
  measured: `print(e)` printed `ValueError: too many values to unpack
  (expected 2)` where CPython prints `too many values to unpack (expected 2)`.

`fire_compiler._namedtuple_tuple_use` no longer refuses 'unpacking' (the one
tuple operation the class can serve); indexing / iteration / tuple builtins /
`_fields` are still refused, because those really do read struct storage as a
tuple.

A STARRED target (`a, *rest = nt`) stays REFUSED, by name, in both places it
could be lowered: the plain-target helper declines it, and the starred branch
of `_gen_stmt_AssignStmt` now refuses a namedtuple before `_materialize_as_list`
turns the struct pointer into a list — which is what it did before, and the
built binary died with `TypeError: object is not iterable` (measured). Building
the middle list correctly needs the tuple protocol the class does not have.

### Measured

| probe | before | after |
|---|---|---|
| `x, y, z, w = Point(1,2,3,4)` (4 fields) | REFUSED | `1 2 3 4` |
| `a, b, c, d = make(5,6,7,8)` (returned by a call) | REFUSED | `5 6 7 8` |
| `n, v = Pair(name='n', value=9)` | REFUSED | `n 9` |
| `m1, m2 = <4-field value>` (wrong arity) | REFUSED | `too many values to unpack (expected 2)` |
| `m1, m2, m3 = <2-field value>` | REFUSED | `not enough values to unpack (expected 3, got 2)` |
| `platform.py` ENTRY | REFUSED (unpacking) | **COMPILED** ci 857,956 B, cpp 0 |
| `ssl.py`, `statistics.py`, `unittest/util.py` | COMPILED | unchanged |

`fire.py build Lib/pprint.py`: 86 `# ERROR` lines over 21 modules (down from
92); still exceeds a 1500 s `timeout` and produces no binary. `platform` now
fails there for an UNRELATED reason — `platform.py:544: unable to locate
module 'java'`, i.e. the lazy function-body import of a module no host build
has (`from java.lang import System` inside `_java_getprop`, which CPython only
resolves if that function is ever called). That is the `lazy` half of the
import-floor plan (function-body imports must not be refused at compile time),
not an unpacking issue.

### Remaining walls, measured one by one as ENTRY compiles

| module | first refusal |
|---|---|
| `inspect.py` | `namedtuple(...)` on a COMPUTED field list (`('frame',) + Traceback._fields`) |
| `pkgutil.py` | `can only concatenate str (not "Ex") to str` |
| `bdb.py` | frame attribute `f_locals` (`CODEGEN_frame_f_locals_and_settrace`) |
| `pdb.py` | async functions |
| `traceback.py` | generator functions |
| `signal.py` | module-level `_wraps` decorator |
| `typing.py` | `'StructDef' object has no attribute 'body'` |
| `tarfile.py`, `http/server.py` | `MojoBytes *` → `MojoList *` coercion (tarfile.py:563, http/server.py:1194) |
| `multiprocessing/resource_tracker.py` | a name bound to `MojoBytes *` and to a tagged word |
| `platform.py` (as an IMPORT) | lazy `import java` in a function body |
| `random`, `runpy`, `test.support`, `email.*` | the ambiguity/polymorphic/3-arg-`type()` walls already listed |
| `pydoc.py`, `re/__init__.py` | **COMPILED** |

### Verification (this tree, this session)

    python3 -m py_compile fire_compiler.py mojo/backend_gimple/emit_stmts.py \
        test_gimple_runner.py                                       -> OK
    python3 test_gimple.py                          -> 481 passed, 1 failed
    python3 test_import_missing_module_diagnostic.py-> all tests passed (15)
    python3 test_ambiguous_import_diagnostic.py     -> all tests passed (8)
    test_namedtuple_unpack_reads_fields_matches_cpython() -> PASS
    compile_to_gimple(<emit_stmts.py>)  (self-host proxy) -> 6,668,368 B,
        `_unpack_namedtuple_fields` / `_raise_unpack_value_error` present
    compile_to_gimple(<fire_compiler.py>)(self-host proxy) -> 4,457,583 B

The one `test_gimple` failure is the standing
`kinds_marker_does_not_leak_into_a_later_function`.

New regression case:
`test_gimple_runner.py::test_namedtuple_unpack_reads_fields_matches_cpython`
— a 4-field namedtuple unpacked by name, the same unpacked from a helper's
RETURN value, a 2-field one built by keyword, and both wrong-arity cases
printed through `except ValueError as e: print(e)` — compiled and RUN against
CPython.

### Next wall

`platform.py` as an IMPORT: the lazy function-body `import java`. The
import-floor plan's step 1 already names it (`scan(..., lazy=True)` so a
missing module inside a function body is a run-time ImportError, not a
compile-time refusal); it is `emit_resolve`/`module_shared` work, outside this
round's file set. After that, `inspect.py`'s computed namedtuple field list is
the nearest namedtuple item.

## 2026-12-03 (third session) — a call splat binds to the constructor's fields; `ssl` compiles

The second session's next-wall #1. One binder plus one hook in
`emit_calls.py`, plus the namedtuple desugar's splat refusal lifted.

### Measured before

    class C:
        def __init__(self, a, b): self.a = a; self.b = b
    xs = [1, 2]
    C(*xs)

emitted `C___init__(_t8, <the list>, 0)` — the ITERABLE bound to field `a`,
`b` padded with 0 (CPython prints `1 2`), and `C(**kw)` passed the DICT as
`a` (`4348523632 0`). Two independent reasons:

* `_lower_struct_constructor` lowered every positional argument with
  `lower_expr` and left the padding to the single-signature path;
  `_resolve_overload` cannot resolve a splat at all, because a splat's arity
  is a run-time value, so the splat never even reached a binder;
* the `**dict` binder that DOES exist for plain function calls
  (`_try_lower_call_with_dict_spreads`) was not wired into the constructor
  path.

The desugar refused such a construction outright
(`constructing DefaultVerifyPaths with a `*` splat argument …`), so
`ssl.py`/`platform.py` never reached the codegen at all.

### The fix

**`emit_calls.py`** — `_call_splat_parts` + `_bind_call_with_star_splat`
(+ `_bind_call_with_dict_splat`, `_splat_element_pair`), wired into
`_lower_struct_constructor` before overload resolution when the struct has
exactly ONE `__init__` candidate without varargs:

* `*` of a LITERAL list/tuple: the arity is a compile-time fact, so the
  elements fill the positional slots and CPython's errors are decided here
  (too many, unexpected keyword, multiple values, missing argument);
* `*` of any other iterable: `mojo_list_len` is checked against the slots the
  splat must fill, with a real catchable `TypeError` whose message carries the
  run-time count (`mojo_cstr_or_int_str` + `mojo_str_cat`), and each element is
  read with the accessor its parameter type needs (`mojo_list_get_str`,
  `_double`, or the `int64_t` word);
* `**` of a dict: the dict is COPIED first (`mojo_dict_copy` — popping the
  caller's dict emptied it across two `C(**kw)` calls, measured), explicit
  keywords beside it are merged into the copy (a name on both sides raises
  "multiple values for argument"), required parameters get a
  `mojo_dict_contains` guard that raises CPython's "missing 1 required
  positional argument", and a key left over after every parameter was popped
  raises "unexpected keyword argument". The first version of this REFUSED the
  `**dict` + explicit-keyword shape, which turned `json.py`'s `JSONEncoder`,
  `textwrap.py`'s `TextWrapper` and `unittest.mock.MagicMock` into compile
  errors — they are green again with the merge.

It returns None (old path) only when it cannot judge: an unknown or vararg
parameter list, two splats, or `*` together with keywords on a RUNTIME splat
(whether a keyword duplicates a splat-filled slot depends on the splat's
length; `f(*[], x=1)` is legal Python, and that per-slot dynamic decision is
not implemented — it is refused by name rather than miscompiled).

**`fire_compiler.py`** — the namedtuple desugar no longer refuses a splat: the
visible literal arguments still type their fields, the rest keep the
kind-neutral word, and the CALL binder now checks the arity at run time.

### Measured after

| probe | before | after |
|---|---|---|
| `C(*xs).a, .b` with `xs=[1,2]` | `[1, 2] 0` | `1 2` (CPython) |
| `C(*[3,4])` (literal) | `[3, 4] 0` | `3 4` |
| `Wide('a','b',*parts)` (6 fields) | list bound to field 1 | `a b c d e f` |
| `C(**kw)` (twice, one dict) | dict as `a`; then "missing argument" (the pop emptied it) | `5 6` twice |
| `C(**half, b=6)` | — | `5 6` |
| run-time too many / literal too many / too few | silent 0s | `TypeError`, caught |
| missing kw / unexpected kw / multiple values | silent | `TypeError`, caught |
| `ssl.py` ENTRY | REFUSED (`*` splat) | **COMPILED** ci 731,545 B, cpp 0 |
| `platform.py` ENTRY | REFUSED (`*` splat) | next wall: **namedtuple UNPACKING** (`system, release, model, is_simulator = IOSVersionInfo(*result)`) — the class has named fields and no tuple protocol |
| `json/__init__.py`, `textwrap.py` | (not reported before) | **COMPILED** after the `**`-merge fix |

`fire.py build Lib/pprint.py`: 92 `# ERROR` lines over 21 modules (down from
110 over 24); `json`, `textwrap`, `ssl`, `statistics`, `selectors` and
`urllib.parse` no longer appear. The run still exceeds a 1500 s `timeout` (it
compiles many more modules than before, each through the cpp-companion/gcc
path) and produces no binary.

### Remaining walls, measured one by one as ENTRY compiles

| module | first refusal |
|---|---|
| `platform.py` | namedtuple unpacking (`IOSVersionInfo(*result)` unpacked) |
| `inspect.py` | `namedtuple(...)` on a COMPUTED field list (`('frame',) + Traceback._fields`) — the desugar lowers only a literal spec |
| `pkgutil.py` | `can only concatenate str (not "Ex") to str` |
| `bdb.py` | frame attribute `f_locals` (`CODEGEN_frame_f_locals_and_settrace`) |
| `pdb.py` | async functions (`set_trace_async`) |
| `traceback.py` | generator functions |
| `signal.py` | module-level `_wraps` decorator (`COMPILE_FAIL_decorator_application_dropped`) |
| `typing.py` | `'StructDef' object has no attribute 'body'` |
| `tarfile.py`, `http/server.py` | `MojoBytes *` → `MojoList *` coercion (tarfile.py:563, http/server.py:1194) |
| `multiprocessing/resource_tracker.py` | a name bound to `MojoBytes *` and to a tagged word |
| `random`, `runpy`, `test.support`, `email.*` | the ambiguity/polymorphic/3-arg-`type()` walls already listed |
| `pydoc.py`, `re/__init__.py` | **COMPILED** (5,403,409 B / 240,949 B) |

### Verification (this tree, this session)

    python3 -m py_compile fire_compiler.py mojo/backend_gimple/emit_calls.py \
        test_gimple_runner.py                                       -> OK
    python3 test_gimple.py                          -> 481 passed, 1 failed
    python3 test_import_missing_module_diagnostic.py-> all tests passed (15)
    python3 test_ambiguous_import_diagnostic.py     -> all tests passed (8)
    test_call_splat_binds_constructor_fields_matches_cpython() -> PASS
    compile_to_gimple(<emit_calls.py>) (self-host proxy) -> 13,153,336 B,
        `_bind_call_with_star_splat` / `_bind_call_with_dict_splat` present
    compile_to_gimple(<fire_compiler.py>) (self-host proxy) -> 4,454,160 B

The one `test_gimple` failure is the standing
`kinds_marker_does_not_leak_into_a_later_function`.

New regression case:
`test_gimple_runner.py::test_call_splat_binds_constructor_fields_matches_cpython`
— `C(*xs)` twice, `C(*[3,4])`, a 6-field `Wide('a','b',*parts)`, `C(**kw)`
twice on one dict, `C(**half, b=6)`, and every error (run-time too many,
literal too many, too few, missing kw, unexpected kw, multiple values) caught
by the program's own `except TypeError:` — compiled and RUN against CPython.

### Next wall

`platform.py`'s namedtuple UNPACKING, and `inspect.py`'s computed namedtuple
field list — both in the namedtuple lowering this lane already owns. Then the
`MojoBytes *`→`MojoList *` coercions (tarfile:563, http/server:1194), which are
the container-kind class of defect.

## 2026-12-03 (second session) — the shared `namedtuple(...)` wall: TWO walls, both closed for statistics/selectors/unittest.util

Measured first, as entries (`compile_to_gimple(do_imports=False)`) on
`Lib`:

| module | first refusal |
|---|---|
| `statistics.py` | `constructing LinearRegression with keyword or wrong-arity arguments … only with its 2 fields positionally` |
| `ssl.py` | `constructing DefaultVerifyPaths with keyword or wrong-arity arguments … 6 fields positionally` |
| `selectors.py` | `constructing SelectorKey with a non-literal argument for field 'fileobj'` |
| `unittest/util.py` | `constructing _Mismatch with a non-literal argument for field 'actual'` |

and the same four modules as IMPORTS reported a *different* message — `cannot
compile namedtuple(...) here: the compiled path lowers only a module-level
`Name = namedtuple(...)``. So there were **two** walls:

1. `fire_compiler._namedtuple_field_types` typed each field from LITERAL,
   POSITIONAL arguments and refused everything else (that is the four
   messages above);
2. `mojo/middle/module_parse.parse_module_source` — the only path an IMPORTED
   module's source takes — never ran `desugar_namedtuples`, so the entry
   pipeline lowered a module-level namedtuple and an imported module kept the
   `namedtuple(...)` CALL in its tree, where `emit_calls` refuses it by name.
   Statistics/selectors/urllib.parse were therefore uncompilable *as imports*
   while `statistics.py` compiled as an entry.

### The fix

**(1) `fire_compiler.py`, the desugar's construction typing:**
* keyword arguments are matched to fields by NAME (Python's own rule); an
  unknown name, a repeated field, or more positional args than fields is still
  refused — those are programs CPython itself raises TypeError on;
* a float literal types its field `float` (measured: `x: float` emits
  `double x;`, the same as `Float64`), which is what `LinearRegression
  (slope=0.1, intercept=1.5)` needs;
* a non-literal argument (a name, a call, a ternary) no longer refuses: the
  field keeps the kind-neutral `int` word — the same default a never-constructed
  field already had, and the representation the runtime renders by kind
  (`mojo_cstr_or_int_str` walks box/str/bytes/re/struct/int). A literal at
  ANOTHER site still wins, because a literal is a fact about the value;
* a `*`/`**` splat (a `UnaryOp` inside `args`) is refused with a message that
  names the real missing feature instead of claiming wrong arity.

**(2) `mojo/middle/module_parse.py`:** `desugar_namedtuples` runs for imported
modules too, beside `desugar_enums` (same reason: the entry pipeline runs it,
this is the only imported-module path). It runs on a COPY with the refusal
CAUGHT, because `parse_module_source` is also the whole-closure type solver's
parse entry (`funcs_shared.ClosureLoader.resolve` → `parse_module_file`) and
the solver only SUMMARIZES modules it may never compile: a refusal escaping
there was fatal for the whole build (measured: `platform.py`'s
`IOSVersionInfo(*result)` took the pprint build down with a traceback). On
refusal the module keeps its original statements, and `emit_calls` refuses the
leftover call by name if and only if that module is compiled — the same
per-module `# ERROR` every other unlowerable shape gets.

### Measured after

| module | verdict |
|---|---|
| `statistics.py` | **COMPILED** (ci 995,077 B + cpp 9,281 B — its `_fail_neg` generators need a companion, so plain `compile_to_gimple` reports the single-`.ci` limit, not this module's error) |
| `unittest/util.py` | **COMPILED** 140,195 B |
| `selectors.py` | namedtuple wall gone; the ENTRY compile now stops on a pre-existing container-kind coercion (`MojoSet *` → `MojoList *`, selectors.py:317, in `SelectSelector.select`); as an IMPORT it compiles with 0 errors |
| `ssl.py` | still refused, now honestly: `DefaultVerifyPaths(cafile if … else None, capath if … else None, *parts)` is a `*` SPLAT. Behind it, `class _ASN1Object(namedtuple(...))` uses a namedtuple as a BASE CLASS, which this desugar does not lower either |
| `platform.py` | same `*` splat refusal (`IOSVersionInfo(*result)`, platform.py:537) |
| cheap import probes | `import statistics` (sibling copy) → COMPILED ci 825,542 B, 0 module errors; `import selectors` → COMPILED 673,064 B, 0 module errors |
| `fire.py build Lib/pprint.py` | `statistics`, `selectors` and `urllib.parse` NO LONGER APPEAR in the report (they were 2 lines each); the solver no longer dies. The run now exceeds a 900 s `timeout` (more modules compile, so more C + gcc; `parse_module_file` itself is 0.03-0.12 s per stdlib module, so the desugar is not the cost) and still produces no binary |

### Verification (this tree, this session)

    python3 -m py_compile fire_compiler.py mojo/middle/module_parse.py test_gimple_runner.py -> OK
    python3 test_gimple.py                          -> 481 passed, 1 failed
    python3 test_import_missing_module_diagnostic.py-> all tests passed (15)
    python3 test_ambiguous_import_diagnostic.py     -> all tests passed (8)
    test_namedtuple_keyword_and_nonliteral_construction_matches_cpython() -> PASS
    compile_to_gimple(<fire_compiler.py>)  (self-host proxy) -> 4,426,885 B
    compile_to_gimple(<module_parse.py>)   (self-host proxy) -> 65,747 B

The one `test_gimple` failure is the standing
`kinds_marker_does_not_leak_into_a_later_function` (`mojo_list_get_boxed=2`,
want 1).

New regression case: `test_gimple_runner.py::test_namedtuple_keyword_and_nonliteral_construction_matches_cpython`
— two module-level namedtuples, one constructed entirely by keyword with a
float and a str field, one built from a helper whose arguments are names
(unknown-typed fields), plus a keyword construction; compiled and RUN against
CPython (which pins `Pair(left=1.5, right='x')`, the generated `__repr__`, and
`Rec(a=1, b=2)` for the kind-neutral fields).

### Next wall

1. **`*`/`**` splats in a call.** Not a namedtuple problem: `C(*xs)` on a
   two-field class currently passes the LIST as `a` and leaves `b` 0 (measured,
   CPython prints `1 2`) — a silent wrong answer for every class. That is the
   missing feature behind ssl.py and platform.py, and it needs the call
   lowering (`emit_calls`), not this desugar.
2. A namedtuple as a BASE CLASS (`class X(namedtuple(...))`, ssl's
   `_ASN1Object`) — the desugar lowers only `Name = namedtuple(...)`.
3. Then the modules whose own bodies still refuse: `selectors`' container-kind
   coercion at :317 (entry only), `typing` (`'StructDef' object has no
   attribute 'body'`), `email._header_value_parser`/`headerregistry`/`message`,
   `tarfile`'s bytes→list, `signal`'s module-level `_wraps`
   (`COMPILE_FAIL_decorator_application_dropped`), and the `ipaddress` cpp
   companions.

## 2026-12-03 — `enum.py` as an IMPORTED module: `issubclass`'s first operand is a class, not a container

The fifth entry's next-wall #2, first half. One rule in
`mojo/middle/infra_infer.py`; no other file changed.

### The wall, and where it actually came from

The `pprint` link build reported

    # ERROR: compiling imported module 'enum' — issubclass() argument
    'enumeration' is not a class (statically typed MojoList *)

while `enum.py` compiled as an ENTRY (3 MB of C). The refusal is
`emit_calls._issubclass_refuse_known_nonclass` firing on the operand's static
C type (`MojoList *`), and the site is enum.py:1940 —
`verify.__call__(self, enumeration)`, whose body is `issubclass(enumeration,
Flag)`, `enumeration.__members__...items()` and `set(e.value for e in
enumeration)`.

Measured with a one-line instrumentation of `gen._inferred_param_types` at
that site, the two pipelines disagreed about the SAME function and body:

| path | `_inferred_param_types['verify___call__']` |
|---|---|
| entry | `{'self': 'verify *'}` → `enumeration` stays `int64_t`, module compiles |
| imported (temp_gen) | `{'self': 'verify *', 'enumeration': 'MojoList *'}` → refused |

So this was never "the temp_gen lacks the entry pipeline's class state": it
was an inference answer that depended on pass ordering. The body's iteration
evidence (`set(e.value for e in enumeration)`) reached the signature in the
imported path only, and a container-typed operand can never be the class word
`issubclass` needs.

### The fix

`_infer_param_types` now leaves a parameter passed as the FIRST argument of
`issubclass(...)` the kind-neutral `int64_t` — the same rule, 40 lines above,
that already keeps an `isinstance(param, ...)` operand polymorphic. The
justification is the language's: `issubclass`'s first operand IS a class (or a
tuple of classes), never an element-typed container, so iteration/subscript
evidence about that name is not evidence about its C type, and the runtime
class table answers for whatever word arrives.

### Measured

* Cheap repro (`enumtest`: a copy of `enum.py` beside a two-line
  `import enum` entry, so the sibling is compiled through the temp_gen path
  without dragging in enum's whole closure — 2.9 s):

      before: # ERROR: compiling imported module 'enum' — issubclass() argument
              'enumeration' is not a class (statically typed MojoList *)
      after:  ci = 2,796,353 B, cpp = 0 B, 0 module errors

  (`compile_to_gimple` alone refuses this entry with "20 C++20-coroutine
  generator symbol(s) ... whose definitions are in a companion .cpp" — enum's
  `Flag.__iter_member` generators — so the measurement uses
  `compile_to_gimple_with_cpp`; that is the single-.ci limit, not enum's
  error.)

* `fire.py build Lib/pprint.py`: the `enum` line is GONE from the report.
  What remains there is every module's OWN refusal (measured standalone as
  entries, so none of them is an import-path bug):

      statistics         constructing LinearRegression with keyword or wrong-arity arguments;
                         the compiled path lowers namedtuple LinearRegression only (entry too)
      urllib.parse       generator function(s) _generate_unquoted_parts (entry too)
      signal             decorator '_wraps' on 'pthread_sigmask' is inside a module-level block (entry too)
      email.*            polymorphic struct receiver, 3-arg type(), tagged/container mix
      typing             'StructDef' object has no attribute 'body'
      tarfile            cannot coerce MojoBytes * to MojoList * (tarfile.py:563)
      ipaddress          the cpp companion shapes (std::function cast, address_class arity)

  No binary is produced (those walls plus the cpp shapes).

* Per-module entry table (in-process, this tree): `enum` 3,010,015 B,
  `quopri` 297,833, `re/__init__.py` 241,531, `unittest/loader.py` 368,951,
  `os.py` ci 369,563 + cpp 40,844, `ipaddress.py` ci 2,211,041 + cpp 34,040,
  `pprint.py` 427,676 — all COMPILED, same verdicts as the fourth/fifth
  entries (the byte counts drift with the concurrent lanes' commits).

### Verification (this tree, this session)

    python3 -m py_compile mojo/middle/infra_infer.py test_gimple.py      -> OK
    python3 test_gimple.py                          -> 481 passed, 1 failed
    python3 test_import_missing_module_diagnostic.py-> all tests passed (15)
    python3 test_ambiguous_import_diagnostic.py     -> all tests passed (8)
    compile_to_gimple(<infra_infer.py>) (self-host proxy) -> 3,906,676 B

The one `test_gimple` failure is the standing
`kinds_marker_does_not_leak_into_a_later_function` (`mojo_list_get_boxed=2`,
want 1), unchanged from the second entry's measurement.

New regression case: `test_gimple.py::imported_issubclass_arg_is_not_inferred_a_container`
— a sibling `issubclass_shapes.py` (`def check(cls)` that iterates `cls` and
returns `issubclass(cls, Base)`) imported by a two-line entry, compiled through
the imported-module path; asserts no `# ERROR: compiling imported module`, no
`MojoList * cls`, and that the emitted signature kept `int64_t cls`.

### Next wall

The import-path class of wall is now empty for this closure: every remaining
`# ERROR` line names a module whose OWN body refuses as an entry, and they are
one-wall-each rather than shared — `namedtuple(...)` (statistics, ssl,
selectors, unittest.util; all `COMPILE_FAIL_collections___init__`),
`typing`'s `StructDef.body`, `email.*`, `tarfile`'s bytes/list, `signal`'s
module-level `_wraps` (`COMPILE_FAIL_decorator_application_dropped`), and the
`ipaddress` cpp companions. The shortest of those to close next is
`statistics`' namedtuple-with-keyword-arguments construction, which is the same
`namedtuple` wall five modules share.

## 2026-12-02 (fifth session) — `pprint`'s `next_ent`/`ent` copy: the tagged-name rule claimed a box for a plain list iterator

The fourth entry's (1). One predicate changed, in `emit_infra.tagged_next_bind_name`.

### The repro and the exact failure

The 12-line repro recorded by the fourth entry (`it = iter(items)`, `next_ent =
next(it)`, then `ent = next_ent` inside a `while`), CPython prints `1 2 3`.
Compiled, it did not produce wrong output — it produced NO output, because the
module was refused at the second store:

    internal: copy of a tagged for-loop target into 'ent' did not keep the box
    (source 'next_ent')

Raised from `emit_stmts._gen_stmt_AssignStmt`, whose invariant is:
`tagged_next_bind_name(name)` says every store into `name` is a tagged word, so
a store that cannot keep the box is an internal inconsistency and refused.

### Root cause: the rule answered a shape question, not the tagging question

`emit_infra.tagged_next_bind_name` accepted ANY `name = next(g)` whose `g` is
bound exactly once — "so it is one generator" — and did not ask whether that
generator's yields are TAGGED. pprint's `_format_items` (pprint.py:441-446) is
`it = iter(items)` / `next_ent = next(it)` / `ent = next_ent`: `it` is a plain
LIST iterator, whose element is lowered as a TYPED accessor read
(`mojo_list_get_int` for the int repro), so nothing is boxed at all. The rule
claimed a box for `next_ent` anyway; the store of `next(it)` never kept one
(there was nothing to keep — it is not gated by the refusal), and the first
COPY of the name then tripped the invariant. `pprint.py` could therefore not be
compiled at all.

### The fix

`tagged_next_bind_name`'s `next(...)` arm now also requires
`_tagged_generator_iterable(gen, v.args[0])` — the precise question
(`_generator_api[<fn>]['mixed_slots']`), already used by `tagged_mixed_name`,
which resolves the iterable through a local bound once to a generator CALL.
A genuinely mixed generator keeps the rule (and its box); a plain iterator
stops claiming one. One predicate, no new table.

### Measured

| probe | before | after |
|---|---|---|
| the 12-line repro | REFUSED (the message above) | **COMPILED** 31,962 B; emitted `ent = next_ent;` between two `int64_t` locals fed by `mojo_list_get_int` |
| the same repro built and run | — | prints `1`, `2`, `3`, rc=0 (CPython identical) |
| `pprint.py` | REFUSED | **COMPILED** 424,394 B (`compile_to_gimple`), and the same 424,394 B + cpp 0 B on `compile_to_gimple_with_cpp` (no coroutine companions) |
| `enum` / `quopri` / `re/__init__.py` / `unittest/loader.py` / `os.py` / `ipaddress.py` | the fourth entry's table | byte-for-byte UNCHANGED (3,008,036 / 296,157 / 239,998 / 368,951 / ci 368,881+cpp 40,844 / ci 2,208,663+cpp 34,040) |
| `fire.py build Lib/pprint.py` (link mode) | pprint's OWN refusal, plus the closure's | pprint is not named anywhere; the build still fails on OTHER modules (below) |

Regression half: `test_gimple_generator_runner.py::run_tagged_word_bind_tests`
— the 11 cases that pin a REAL tagged next over a mixed generator
(`x = next(g)`, a copy `y = x` then `print(y, x)`, arithmetic on the box, `is
None`, the cpp path) — all 11 PASS with the tightened rule.

### Verification (this tree, this session)

    python3 -m py_compile mojo/backend_gimple/emit_infra.py test_gimple_runner.py   -> OK
    python3 test_gimple.py                          -> 480 passed, 1 failed
    python3 test_import_missing_module_diagnostic.py-> all tests passed (15)
    python3 test_ambiguous_import_diagnostic.py     -> all tests passed (8)
    run_tagged_word_bind_tests()                    -> 11 passed, 0 failed
    test_plain_list_iterator_next_copied_between_locals_matches_cpython() -> PASS

The one `test_gimple` failure is the standing
`kinds_marker_does_not_leak_into_a_later_function` (`mojo_list_get_boxed=2`,
want 1), unchanged from the second entry's measurement and not this lane's.

New regression case:
`test_gimple_runner.py::test_plain_list_iterator_next_copied_between_locals_matches_cpython`
— the 12-line repro plus a straight `a = next(it)` / `b = a`, compiled and RUN
against CPython.

### Correction to the fourth entry's `ipaddress` row

The fourth entry said the two recorded `ipaddress` cpp errors were "GONE"
because `compile_to_gimple_with_cpp(ipaddress.py)` succeeds. That measures cpp
GENERATION only, and the link build compiles a different unit: `fire.py build
pprint.py` — whose closure includes `ipaddress` — still fails g++ with exactly

    invalid cast from type 'std::function<long long int()>' to type 'int64_t'
    too many arguments to function 'int64_t ipaddress__BaseNetwork__address_class(_BaseNetwork*)'

so those two cpp shapes stand, and the fourth entry's row should be read as
"generation OK, link build still fails". The per-module numbers themselves are
unaffected (they are all generation-level).

### Two more walls the pprint link build measured (pre-existing, NOT this round's)

`fire.py build Lib/pprint.py` now gets past pprint and reports exactly two
imported-module errors from its closure:

    # ERROR: compiling imported module 'enum'       — issubclass() argument 'enumeration' is not a class (statically typed MojoList *)
    # ERROR: compiling imported module 'statistics' — cannot compile namedtuple(...) here

Both modules compile standalone today (`enum.py` 3,008,036 B, `statistics.py`
was already a documented namedtuple wall). So `enum` has a path-dependent
failure: fine as an ENTRY, refused as an IMPORTED module — the temp_gen that
compiles an import starts without the class/struct state the entry pipeline
built. That is the next concrete import-floor item after this round's, and it
is measurable without any closure (compile `enum.py` alone, then as an imported
module of a two-line entry).

### The next wall this exposed (measured, pre-existing, NOT this round's)

`pprint` now COMPILES, but a heterogeneous list iterator still miscompiles at
RUN time, and it does so with no `next()`, no copy and no tagged name involved:

    def f(items):
        for x in items:
            print(x)
    f([1, 'x', 2.5])        # CPython: 1 / x / 2.5; compiled: 1 / x / SIGSEGV

(SIGSEGV inside `mojo_print`; the same crash happens for the `iter`/`next`
spelling, so it predates this change.) The element accessor chosen for a list
literal passed to an untyped parameter:

| literal | accessor | slot-kinds marker |
|---|---|---|
| `[1, 2]` | `mojo_list_get_boxed_tagged` | yes |
| `['a', 'b']` | `mojo_list_get_str` | no |
| `[1.5, 2.5]` | `mojo_list_get_double` | yes |
| `[1, 'x', 2.5]` | **`mojo_list_get_str`** | yes |

i.e. `[1, 'x', 2.5]` stores KINDED slots but is read as `str`, so its int and
double elements are read as `char *`. The fix belongs to the element-kind
inference for a heterogeneous list literal / the for-loop read over a kinded
list (the boxed accessor, as `[1, 2]` already gets), which is a different file
from this round's. That is the wall `pprint`'s `_format_items` would hit at
runtime, after everything else.

### What is still NOT done, in order

1. The heterogeneous-list element accessor above (pprint's runtime behaviour).
2. `enum` as an IMPORTED module (it compiles as an entry; the temp_gen refuses
   it) — then `statistics`' namedtuple.
3. The `unittest` relative-import resolution (`from .case import ...` → bare
   `case` in the imported-module path).
4. The `ipaddress` cpp shapes (`std::function` cast, `address_class` arity,
   plus the `char*`↔`int64_t` / `Popen*`→`int` / `.rstrip`-on-`char*` ones the
   fourth entry measured).
5. `TryStmt` handler/else/finally collection (measured plan in the fourth entry).
6. Then the three async functions this doc is named for.

## 2026-12-02 (fourth session) — the value read lands as a tuple; the per-module wall list re-measured (four of six are gone); `__main__` is runtime-provided

Two edits, both in the import/lowering lane, plus the per-module re-measurement
below. No full-closure run this round: the instrument is a single-module
compile (`compile_to_gimple(..., do_imports=False)`, or
`compile_to_gimple_with_cpp` where the module owns coroutine generators).

### 1. `sys.builtin_module_names` as a VALUE (`emit_exprs._lower_MemberExpr`)

The third entry's (a). The module-level prefold covers
`_names = sys.builtin_module_names`; a bare EXPRESSION had no arm, so
`len(sys.builtin_module_names)` / `x in sys.builtin_module_names` /
`print(sys.builtin_module_names)` all lowered to
`_mojo_dispatch_getattr(<bare sys marker>, "builtin_module_names")` — obj=NULL
there, a fatal run-time `AttributeError`. The new arm sits beside the
`sys.platform` one and reuses both existing pieces rather than adding a third
spelling: the VALUE is `gen._eval_const(node)` (comptime's own host fold, which
DECLINES on the self-hosted compiler because its `sys` has no such attribute —
the arm then falls through to the previous behaviour), and the SHAPE is
`module_shared._gmi_host_const_literal`, the same AST-literal builder the
module-level prefold uses. It lowers through the ordinary TupleExpr path
(list + `mojo_mark_as_tuple` + element kinds), because CPython's value IS a
tuple.

Measured on the four shapes that matter (emitted C, then the built binary):

| probe | before | after |
|---|---|---|
| `n = len(sys.builtin_module_names); print(n > 0)` | getattr on the bare marker | tuple literal + `mojo_list_len` |
| `print('posix' in sys.builtin_module_names)` | getattr | tuple literal + membership |
| `print(sys.builtin_module_names)` | getattr | tuple literal |
| `first(sys.builtin_module_names)` (passed to a function) | getattr | tuple literal |
| `unittest/loader.py`, the whole real module (its `the_module.__name__ in sys.builtin_module_names`) | 358,391 B, **1** attribute read | 368,951 B, **0** attribute reads |

`fire.py build` of the membership/len/iteration probe prints exactly CPython's
five lines (`True`, `False`, `True`, `found posix by iteration`, `True`), rc=0.
Before the arm the same program died with `AttributeError:
builtin_module_names` at its first read. Real readers of the value:
`pydoc.py:504`, `pyclbr.py:144`, `modulefinder.py:489`, `unittest/loader.py:309`.

### 2. `_module_missing`: `__main__` is not a missing module (`emit_resolve`)

The previous entry's Measurement 3, landed as the one-line exemption it called
for: `find_spec('__main__')` RAISES `ValueError: __main__.__spec__ is None` for
a script/`-c` main, and the probe's `except` read that as "missing". `pdb.py`'s
`import __main__; __main__.__dict__...` (line 2558) is the real reader.
`import __main__` and `from __main__ import x` compile; `import mian` still
refuses with the same diagnostic. What the compiled runtime can do with
`__main__`'s ATTRIBUTES is a separate, unmodelled question (there is no
provider), so this removes a false compile-time refusal, not the runtime gap.
(Landed and committed with the merge; `_module_missing` now answers `False` for
`_mn == '__main__'` before it ever asks `find_spec`.)

### The per-module wall list, re-measured (this tree)

| module | recorded wall (second entry) | measured now |
|---|---|---|
| `enum.py` | `issubclass() argument 'enumeration' is not a class (statically typed MojoList *)` | **COMPILED** 3,008,036 B |
| `quopri.py` | `cannot coerce MojoList * to MojoBytes *` (`encode_write`) | **COMPILED** 296,157 B |
| `re/__init__.py` (3.14: a package) | `re`'s dual-kind `code` | **COMPILED** 239,998 B |
| `unittest/loader.py` | `issubclass() argument 'testCaseClass' is not a class (MojoList *)` | **COMPILED** 368,951 B, 0 `builtin_module_names` reads |
| `os.py` | `unable to locate module 'nt'`, then `AttributeError: builtin_module_names` | **COMPILED** whole module: ci 368,881 B + cpp 40,844 B (`compile_to_gimple_with_cpp`) |
| `ipaddress.py` | cpp: `invalid cast from std::function<long long int()> to int64_t`, `too many arguments to address_class` | **both recorded cpp errors are GONE**; ci 2,208,663 B + cpp 34,040 B generated. The link build still fails g++ on DIFFERENT shapes — `invalid conversion from 'char*' to 'int64_t'` (2 sites), `cast from 'Popen*' to 'int' loses precision`, `request for member 'rstrip' in difflib__keep_original_ws(...)`, of non-class type `char*` — and on the two import resolutions below |
| `pprint.py` | `internal: copy of a tagged for-loop target into 'ent' did not keep the box (source 'next_ent')` | **unchanged** |

Four of the six recorded member-module walls are closed, and the two
`ipaddress` cpp errors are closed with them. `enum`/`re`/`unittest.loader` went
with the enum/class-table work of the concurrent lane, `quopri` with the
container-kind work, `os` with this doc's own two rounds.

`pprint` minimal repro (12 lines, `compile_to_gimple(do_imports=False)`):

    def f(items):
        it = iter(items)
        try:
            next_ent = next(it)
        except StopIteration:
            return
        last = False
        while not last:
            ent = next_ent
            try:
                next_ent = next(it)
            except StopIteration:
                last = True
            print(ent)
    f([1, 2, 3])

→ `internal: copy of a tagged for-loop target into 'ent' did not keep the box
(source 'next_ent')`. That is `next()`'s tagged word copied between two
ordinary locals, i.e. tagged-slot codegen (`emit_stmts`/`emit_loops`), NOT this
lane; pprint needs it before anything else there.

### The remaining import-path walls, measured by the `ipaddress` link build

    # ERROR: compiling imported module 'pdb'          — pdb.py:2558 unable to locate module '__main__'  [FIXED this round]
    # ERROR: compiling imported module '.async_case'  — unittest/async_case.py:6 unable to locate module 'case'
    # ERROR: compiling imported module 'unittest'     — unittest/__init__.py:78 unable to locate module 'async_case'

The two `unittest` lines are ONE defect: inside a package module, `from .case
import ...` is resolved as the BARE `case` in the imported-module path, so a
relative import loses its package anchor. That is
`_module_candidate_paths_from` / relative-import resolution, the area the
concurrent lane was working in (its Python-3 absolute-import rule for bare
names, commit `650b8ce6d`); this round did not touch it, and it is why
`unittest` cannot be part of any closure that reaches it.

### (b) `TryStmt` arms: measured precisely, NOT landed

The collector walks only `TryStmt.body`. Measured with
`compile_to_gimple(..., do_imports=True)` and a missing-module import in each arm:

| probe | result |
|---|---|
| `try: import totally_fake_module_zz` / `except ImportError: pass` | REFUSED (the body IS walked) |
| `try: x = 1` / `except ImportError: import totally_fake_module_zz` | **COMPILED** — handler not walked |
| `try: x = 1` / `except ImportError: from totally_fake_mod_zz import thing` | **COMPILED** |
| `try: x = 1` / `except ImportError: pass` / `else: import totally_fake_module_zz` | **COMPILED** |
| `try: x = 1` / `finally: import totally_fake_module_zz` | **COMPILED** |

The fix is mechanical: split `TryStmt` out of the `(WhileStmt, ForStmt,
TryStmt)` arm of `module_shared._collect_import_modules_rec` and walk
`stmt.handlers[*].body`, `stmt.else_body`, `stmt.finally_body` — no folding,
every arm can run. The reason it is not landed is that it ENLARGES the
collected set for every module, and a handler-only import of a module that does
not compile would turn a working build into a failing one. Measured on the one
real instance in reach — `random.py`'s `except ImportError: from hashlib import
sha512` — `hashlib.py` compiles standalone (131,995 B), so `random` would not
newly break; a wider audit (which handler-only imports exist across the
contextlib closure, and does each compile?) is the precondition for landing it.

### Verification (this tree, this session)

    python3 -m py_compile mojo/backend_gimple/emit_exprs.py mojo/backend_gimple/emit_resolve.py \
        test_import_missing_module_diagnostic.py test_gimple_runner.py            -> OK
    python3 test_import_missing_module_diagnostic.py  -> all tests passed (15; 2 new)
    python3 test_ambiguous_import_diagnostic.py       -> all tests passed (8)
    python3 test_gimple.py                            -> 480 passed, 1 failed
    python3 -c "import test_gimple_runner as t; t.test_sys_builtin_module_names_value_read_matches_cpython()"
                                                      -> PASS (the new run case)
    fire.py build of the value-read probe             -> prints CPython's five lines, rc=0

The one `test_gimple` failure is the standing
`kinds_marker_does_not_leak_into_a_later_function` (`mojo_list_get_boxed=2`,
want 1) recorded by the second entry as the concurrent round's — its source has
no import and no `sys` reference, and the count is unchanged from that
measurement.

New regression cases:
`test_import_missing_module_diagnostic.py::test_builtin_module_names_value_read_is_a_tuple_literal`
(C shape: the attribute name cannot appear; the value is a marked tuple),
`::test_dunder_main_is_runtime_provided` (both `__main__` forms compile, a typo
still refuses), and
`test_gimple_runner.py::test_sys_builtin_module_names_value_read_matches_cpython`
(compiled stdout == CPython for `len`, membership, iteration and element
identity).

### What is still NOT done, in order

1. `pprint`'s tagged-local copy (not this lane; minimal repro above).
2. The `unittest` relative-import resolution (`from .case import ...` → bare
   `case` in the imported-module path).
3. The cpp shapes the `ipaddress` link build still hits (`char*`↔`int64_t`,
   `Popen*`→`int`, `.rstrip` on a `char*` receiver).
4. `TryStmt` handler/else/finally collection (measured plan above).
5. Then the three async functions this doc is named for.

## 2026-12-02 (third session) — `sys.builtin_module_names` folds to the host's value, and the `do_imports` closure collector is fold-aware

Both walls the second entry left are closed. Three files changed:
`mojo/middle/comptime.py` (the fold + the shared arm-liveness rule),
`mojo/middle/module_shared.py` (the module-level constant fold and the
collector), and `mojo/backend_gimple/emit_resolve.py` (its IfStmt arm now
calls the SHARED rule instead of keeping its own copy of it — the only edit
there). `imports.py` needed nothing this round; the platform-absent table from
the first session already carries the diagnostic half.

### 1. `sys.builtin_module_names` — a comptime fold AND a module-level value fold

Three pieces, because the compile-time answer alone is not enough:

1. **`comptime.eval_const` folds `sys.builtin_module_names`** to
   `tuple(sys.builtin_module_names)` of the COMPILING process (CPython), and
   `_const_foldable` gates it on `eval_const(...) is not None` exactly like
   `sys.byteorder`. One table spells the set — `HOST_CONST_SYS_MEMBERS` +
   `sys_host_const_member(node)` + `host_const_value(node)` — so the value, the
   shape test and the module prefold below cannot drift apart (the
   `byteorder` value/fold disagreement is what that consolidation removes).
   The `AttributeError` guard is load-bearing: once comptime.py is compiled by
   mojoc, its `sys` is the compiled stdlib's, which exposes no
   `builtin_module_names`, so the fold DECLINES there and the self-hosted build
   keeps its pre-fold behaviour instead of deleting a live branch.
2. **The module-level prefold rewrites `NAME = sys.<host constant>` into the
   literal it stands for** (`module_shared._gmi_prefold_host_const_assigns`).
   Folding the condition alone is half a fix: os.py:33's assignment still
   lowered to `_mojo_dispatch_getattr(<bare sys marker>, "builtin_module_names")`
   — obj=NULL in that dispatch — so the program died at module init, before any
   branch. The rewrite is what removes the runtime read; the global then holds
   a real tuple (a `TupleExpr` of the same strings, which lowers to the list
   the membership test would need) and `gen._comptime_vals` gets the name too.
   Top level only: a name a conditional arm may never assign is not a module
   constant, and folding it would let a later branch be picked that Python
   could not have taken.
3. `sys.platform` is deliberately NOT rewritten — it already has a value arm of
   its own in `_lower_MemberExpr` (literal), and this fold must not become a
   second spelling of it. `host_const_value` therefore answers only
   `byteorder`/`builtin_module_names`.

Measured on the os.py head (same source, `compile_to_gimple(..., do_imports=True)`;
the two earlier states reproduced in-process by disabling the fold — `HEAD` by
making `comptime.sys_host_const_member` answer None, `fold only` by making the
prefold a no-op — never by reverting a file):

| state | C bytes | `"builtin_module_names"` read | runtime `in` dispatches | `/* module marker */` (the `nt` import) |
|---|---|---|---|---|
| HEAD (no fold) | 28694 | 1 (a getattr at module init) | 2 | 1 |
| fold only, no RHS fold | 27371 | 1 (the same getattr — still fatal) | 0 | 0 |
| landed (both) | 34780 | **0** | **0** | **0** |

End to end (`python3 fire.py build -o oshead.out oshead.py`,
the probe file having exactly os.py's head shape): before this round the binary
printed `Unhandled exception: AttributeError: builtin_module_names` and exited 1;
after, it prints `1` and exits 0 (CPython prints 1). The same probe built at the
intermediate "fold only, no RHS fold" state ALSO died with that AttributeError,
which is why the RHS fold exists and is pinned by the test.

### 2. `module_shared._collect_import_modules_rec` — fold-aware arms, one rule

The `do_imports` closure collector walked every arm of every `if`, so it
collected (and `_compile_imported_module` then refused) imports in arms the
lowering drops. It now folds each arm's condition with
`comptime.branch_condition_state` — the pure tri-state evaluator, no `gen`,
which is what a pre-generation walker can have — against a table built from the
module's own top-level constants (`_gmi_toplevel_host_const_bindings`: plain
assignments and `comptime NAME = ...`, folding the SAME names the lowering
folds, immutable values only — a list can be mutated before its branch runs, so
a list binding stays unknown and its arms are scanned).

The arm-liveness RULE itself moved to one place, `comptime.live_branch_bodies`,
and `emit_resolve._register_link_imports`'s IfStmt arm now calls it too instead
of keeping a second copy. Only the FOLDER is per-site (the link scan has a `gen`
and keeps `gen._eval_const_bool_state`, so no fold it had is lost). Measured in
process, `compile_to_gimple(..., do_imports=True)`, the old walk reproduced by
monkeypatching `live_branch_bodies` to return every arm:

| probe | old (every arm) | landed |
|---|---|---|
| `if sys.platform == 'win32': import totally_fake_module_zz` (module level) | REFUSED | **COMPILED** |
| `if sys.platform != 'win32': import totally_fake_module_zz` (live arm) | REFUSED | REFUSED |
| `if len(sys.argv) > 99: import totally_fake_module_zz` (unfoldable) | REFUSED | REFUSED |
| the os.py head, fake import in the dead `elif 'nt' in _names:` arm | REFUSED | **COMPILED** |
| dead win32 arm inside a function body | REFUSED | **COMPILED** |

Same outcome for the neighbouring shapes: a module-level `iswin = sys.platform
== 'win32'` folds dead (COMPILED) while `darwin = sys.platform == 'darwin'`
folds live (REFUSED — the arm really runs on this host), `comptime flag = False`
folds dead, and a list constant (`L = ['nt']`) stays conservative (REFUSED), which
is the direction that cannot hide a real import.

### Verification (this tree, this session)

    python3 -m py_compile mojo/middle/comptime.py mojo/middle/module_shared.py \
        mojo/backend_gimple/emit_resolve.py test_import_missing_module_diagnostic.py  -> OK
    python3 test_import_missing_module_diagnostic.py   -> all tests passed (13; 4 new)
    python3 test_ambiguous_import_diagnostic.py        -> all tests passed (8)
    python3 test_regress_stat_comptime.py              -> PASS (import_module_comptime_regression)
    python3 test_module_cache.py                       -> 189 passed, 0 failed
    python3 test_gimple.py                             -> 479 passed, 2 failed (both not this round)
    compile_to_gimple(<each changed file>, do_imports=False)  (self-host proxy) ->
        comptime.py 1235409 B, module_shared.py 2274811 B, emit_resolve.py 4943084 B,
        every new symbol present in the emitted C
    compile_to_gimple(Lib/random.py, do_imports=False) -> 677738 B, byte-identical
        to the second entry's measurement (no codegen drift on a file with no
        `sys` host constants)
    python3 tools/dangling_doc_refs.py --ratchet       -> no new dangling citation

The two `test_gimple` failures are not this round's, and the tree is NOT clean:
a concurrent lane has uncommitted edits in `runtime/fire_runtime.c`,
`emit_exprs.py`, `emit_loops.py`, `ast_rewriter.py`, `emit_methods.py`,
`module_parse.py` and `rt_sigs.py` (measured with `git status`), which is why
`emit_exprs.py` was off limits for the value-read half of §1:
  * `kinds_marker_does_not_leak_into_a_later_function` (`mojo_list_get_boxed=2`,
    want 1) — the failure the second entry already measured and attributed to
    the c-analyzer round; its source has no import and no `sys` reference at all.
  * `dynamic_attribute_runtime_getattr_miss_calls_raise_attributeerror` — reads
    `runtime/fire_runtime.c`'s `mojo_obj_getattr` body, which that lane is
    editing live (their diff adds `_class_lookup` calls inside it).
The AST census `every_ast_mutation_site_invalidates_the_walk_memo` DID catch
this round once: the prefold writes `stmt.value`, and the memo must be dropped —
`_gmi_prefold_host_const_assigns` now calls `_walk_ast_invalidate(_cn)` right
after the write (which is also the correct behaviour, not just the test's
demand), and the census passes.

`test_module_cache.py` (189/0) and `test_regress_stat_comptime.py` were
re-run after that last edit: the former could not start, because the shared
tree is at that moment carrying the other lane's UNRESOLVED MERGE CONFLICT in
`mojo/backend_gimple/emit_methods.py` (lines 7528-7558, `<<<<<<< Updated
upstream`) — `import gimple_codegen` raises `SyntaxError` there, so every
compile in the tree fails, mine and theirs alike. That is a tree state, not a
result: re-run both once that file imports again.

### The full-closure measurement, and why it is not the number to read

A full `compile_to_gimple(..., do_imports=True)` closure was attempted twice and
is not a usable instrument on a stdlib entry file:

- `import os` as the source: resolves as a runtime-provided module and inlines
  nothing (26 KB of C in 0.1 s), so it measures nothing at all;
- `Lib/os.py` itself as the entry: the closure it builds reaches
  `inspect`/`pkgutil`/`runpy`/`platform`/`unittest`/`test.support`/`setuptools`,
  far beyond os.py's own top-level imports because the collector also walks
  function bodies (an arm this round deliberately did NOT change), and each
  module goes through the cpp-companion link path. That run reached
  **50m43s and 26.8 GB RSS** (growing ~45 MB/s when sampled) with 233
  `# ERROR: compiling imported module` lines — `enum`, `quopri`, `re`, `pprint`,
  `statistics`, `urllib.parse`, `ssl`, `tarfile`, `email.*`, `pkgutil`, `runpy`,
  `unittest.*`, `test.support`, `platform`, `random` — and was TERMINATED with
  `SIGTERM` before its final verdict (pid 54475, my own process, the process-kill
  policy's "report a runaway rather than let it collapse the box" case; the
  machine was down to ~47 GB free and the same tree has another lane running).
`os` itself never appears in that error list, but that is absence of evidence,
not the measurement: what actually proves the file is the head probe in §1,
which builds, links and RUNS. The closure's own size/time is a pre-existing
`CODEGEN_bootstrap_resource_blowup`-class property of `do_imports` on large
stdlib entries and cannot be made worse by this round (the collector only ever
collects FEWER modules now).

The new regression cases live in `test_import_missing_module_diagnostic.py`,
next to the platform-only table test: `test_dead_platform_import_arm_is_not_collected`,
`test_live_import_arm_still_refused`, `test_unfoldable_import_arm_still_refused`,
and `test_os_head_folds_builtin_module_names` (which asserts the emitted C
contains no `"builtin_module_names"` runtime read at all).

`linkmode`/`gate`/`bootstrap` were NOT run (owner's call; the first is a
7200 s-class job).

### What is still NOT done

- **`sys.builtin_module_names` as a VALUE read outside a module-level
  assignment.** `print(sys.builtin_module_names)` still lowers to the generic
  module-marker dispatch and raises `AttributeError` at run time, exactly like
  `sys.platform` did before `_lower_MemberExpr` grew its own arm. The clean fix
  is the analogous arm in `emit_exprs.py` (a `MojoList` of the host's names);
  that file was another lane's this round, which is why the fold landed as a
  prefold rewrite instead. Real stdlib readers of it as a value: `pydoc.py:504`,
  `pyclbr.py:144`, `modulefinder.py:489`, `unittest/loader.py:309`.
- **The collector still does not walk `TryStmt` HANDLERS** (only `TryStmt.body`),
  in both the collector and the link scan. `random.py`'s
  `try: from _sha2 import sha512` / `except ImportError: from hashlib import
  sha512` works because the fallback module is runtime-provided, not because the
  handler is walked. Pre-existing, not this round's subject, but it is the same
  class of "two walkers disagree with the lowering" defect.
- Then the remaining member-module errors the closure still reports (`enum`'s
  `issubclass(<MojoList *>)`, `quopri`'s `MojoList *`→`MojoBytes *`, `re`,
  `pprint`'s tagged for-loop target, `statistics`/`urllib.parse` namedtuple,
  `tarfile`, and the `ipaddress` cpp companions) and finally the three async
  functions this doc is named for.

## 2026-12-02 (second session) — the three backend edits landed: platform-absent modules, exclusive import arms, dead platform branches

`emit_resolve.py` and `emit_funcs.py` were released for this round; `imports.py`
already carried `PLATFORM_ONLY_MODULES`/`is_platform_only` from the first
session. All three changes are measured below.

### 1. `_module_missing` now knows about platform-absent modules (emit_resolve.py)

New last step in `_module_missing`, after `find_spec`, the importer-anchored
search path and `imports.resolve()` have all failed:

    try:
        import imports as _imp2
        if _imp2.is_platform_only(_mn):
            return False
    except Exception:
        pass
    return True

Ordered last on purpose: on a POSIX host `posix`/`pwd`/`fcntl`/... are in the
table AND resolvable, and a resolvable module must be imported for real.

Measured with `compile_to_gimple(..., do_imports=True)`:

| probe | before | after |
|---|---|---|
| `_names = sys.builtin_module_names` + `elif 'nt' in _names: import nt` (the os.py head) | `unable to locate module 'nt'` | COMPILED |
| `if sys.platform == 'win32': import _winapi` (function body) | `unable to locate module '_winapi'` | COMPILED |
| `import _winapi` at module level (shutil/popen_spawn_win32 shape) | refused | COMPILED |
| `import does_not_exist` / `ntx` / `winregg` / `_winapix` | refused | still refused (table is not "anything unresolvable") |

End-to-end runnable case: the function-body `_winapi` probe **builds, links and
runs** and prints `7`, same as CPython. The module-level variant builds too; its
run prints `0` instead of `None` because a module-level `x = None` global is
word 0 in this codegen (pre-existing: `x = None; print(x)` prints 0 on HEAD,
while `print(None)` prints `None`) — unrelated to imports.

`os.py` itself now gets past the `nt` diagnostic but still hits the SECOND wall
from the first session's entry: `_names = sys.builtin_module_names` is not
folded and has no runtime provider (`AttributeError: builtin_module_names`).
That fold was out of scope this round and is unchanged.

### 2. Mutually exclusive import arms are no longer an ambiguity (emit_funcs.py)

`_collect_body_import_bindings` now routes every compound statement through a
new `_collect_body_import_arms`:
- `if`/`elif`/`else` arms, and a `try` body vs each `except` handler, are walked
  against a SNAPSHOT of the pre-construct scope, so arms cannot conflict with
  each other; `try` body+`else` is one arm (sequential), `finally` is sequential
  with the whole statement, `while`/`for`/`with` recurse directly.
- Only what the arms agree on is merged back (a name one arm binds propagates; a
  name two arms bind to the same qualifier propagates; a name two arms bind to
  DIFFERENT modules is left unbound in the frame).
- The same-arm conflict check now compares `import_ambiguity._canonical_home`
  (the module-scope check's rule) instead of raw module strings, so two
  spellings of one re-exported definition are not refused.
- A narrow extra check keeps the loud diagnostic where the arms really are
  irreconcilable: two arms binding one local name to two STATICALLY bound
  functions (`gen._find_symbol_home_module(...)` on both sides) still raise
  `import of 'X' is ambiguous` at the second import. Measured need: with the
  merge only, a sibling-.mojo pair emitted `m2_thing` while only `m1` was
  registered (`gcc: implicit declaration of function 'm2_thing'; did you mean
  'm1_thing'?`) — a call to the fallback's symbol on the happy path, i.e. a
  miscompile. `random`'s pair has no static home on either side (`_sha2` has no
  source; `hashlib.sha512` is built in `globals()`), so it is not affected.

Measured on the real file, same entry point
(`compile_to_gimple(Lib/random.py, do_imports=False)`):

    old flat-arm walk : REFUSED  random.py:163:51: error: import of '_sha512' is ambiguous
    landed arm walk   : COMPILED (677738 bytes of C)

and the full import closure (`import random` → `do_imports=True`) now compiles
with **zero** `# ERROR: compiling imported module` lines (it printed eight
before, `random`/`os`/`shutil`/`sysconfig`/`asyncio.*` among them).
`test_ambiguous_import_diagnostic.py` stays green: same-arm and same-name
straight-line imports still refuse, same-module re-imports still pass.

### 3. The link-mode import scan is fold-aware (emit_resolve.py)

`_register_link_imports`'s `scan()` used to walk every arm of every `if` and
validate importability there, so `if sys.platform == 'win32': import _winapi`
was refused even though the lowering drops that branch. The `IfStmt` arm now
folds the condition with `gen._eval_const_bool_state` (the same evaluator the
lowering uses) through a new `_import_scan_cond_state`:
- `CONST_FALSE` arm → not scanned; `elif`/`else` skipped once a branch is
  `CONST_TRUE`; `CONST_UNKNOWN` → scanned exactly as before.
- A fold that raises answers `-1` (scan), never `0` (skip): a broken fold must
  not delete a live branch's imports.

`fire.py build` measurements:

| probe | result |
|---|---|
| `if sys.platform == 'win32': import totally_fake_module_zz` | **builds and runs**, prints 1 (CPython 1) |
| `if sys.platform != 'win32': import totally_fake_module_zz` (live arm) | still `unable to locate module` |
| `if flag: import totally_fake_module_zz` (unfoldable) | still `unable to locate module` |
| dead then-arm + live elif / live else | still refused (dead arm skipped, live arm diagnosed) |

### Verification run (this tree, this session)

    python3 -m py_compile imports.py test_import_missing_module_diagnostic.py \
        mojo/backend_gimple/emit_resolve.py mojo/backend_gimple/emit_funcs.py   -> OK
    python3 test_import_missing_module_diagnostic.py                            -> all tests passed (9)
    python3 test_ambiguous_import_diagnostic.py                                 -> all tests passed (8)
    python3 test_gimple.py                                                      -> 480 passed, 1 failed
    python3 tools/dangling_doc_refs.py --ratchet                                -> no new dangling citation

The one `test_gimple` failure is `kinds_marker_does_not_leak_into_a_later_function`
(`mojo_list_get_boxed=2`, want 1). It is NOT from this round: its source has no
import statements at all, and the count is identical with
`emit_funcs._collect_body_import_arms` monkeypatched back to the pre-round flat
walk (measured both ways in one process). It belongs to the concurrent
c-analyzer round's uncommitted `cpp_core`/`emit_funcs`/`module_gen` work.

`linkmode`/`gate` were not run (7200 s job; out of scope for an agent round).

### What is still NOT done

- `sys.builtin_module_names` folding — `os`'s second wall (first session's
  plan, step 3). Needs `comptime.eval_const` + module-level constant recording.
- The `do_imports` closure collector (`module_shared._collect_import_modules_rec`)
  still walks dead arms and function bodies, so `compile_to_gimple(do_imports=True)`
  on a dead-arm import of a NON-platform name still refuses through
  `_compile_imported_module` (measured: `probe_dead` refuses under
  `compile_to_gimple` but builds under `fire.py build`). Step 3 above is the
  link-mode half only, as scoped.
- The BODY pass (`_gen_stmt_FromImportStmt`) still lets the last arm win for a
  post-construct reference; sibling-name pairs are refused up front instead
  (see §2), and making them compile needs arm-scoped save/restore there.
- Then the remaining member-module errors (`enum`/`unittest.loader`
  `issubclass(<MojoList *>)`, `quopri`, `re`, `pprint`, `ipaddress`) and
  finally the three async functions this doc is named for.

## 2026-12-02 — planning round: both "import plumbing" blockers measured (each needs a backend file this round could not touch); the platform-module table landed in `imports.py`

The two closure failures that looked like import plumbing are not plumbing. Each
was isolated to a single call site with a runtime traceback (monkeypatching
`_raise_missing_module` / `ambiguous_import_error` — no file edited), and every
file that must change is `mojo/backend_gimple/emit_resolve.py`,
`mojo/middle/module_shared.py`, `mojo/backend_gimple/module_gen.py` or
`mojo/backend_gimple/emit_funcs.py`. The plan below is executable as written.

**Landed this round — infrastructure, not a fix by itself**
(`imports.py`, in this round's file scope):

- `imports.PLATFORM_ONLY_MODULES` + `imports.is_platform_only(name)`: the
  resolution authority's answer to "is this name a module that only SOME
  platform's CPython build provides?" — `nt`/`_winapi`/`_overlapped`/`_wmi`/
  `msvcrt`/`winreg`/`winsound` (Windows), `posix`/`pwd`/`grp`/`fcntl`/`termios`/
  `resource`/`syslog`/`_posixsubprocess`/`_posixshmem` (POSIX), `_scproxy`
  (macOS). Derived from the checkout's own `PC/config.c` `PyImport_Inittab`,
  `PC/*.c`/`Modules/overlapped.c` and `Modules/Setup.stdlib.in`; removed names
  (`_msi`, `spwd`, `_crypt`, `ossaudiodev`) are absent on purpose so `import
  spwd` keeps its diagnostic. Pinned by
  `test_import_missing_module_diagnostic.py::test_platform_only_module_is_not_a_typo`
  (`import-missing-module-diagnostic`, tiny) and by compiling `imports.py`
  itself through the GIMPLE path (161933 bytes of C, both new symbols present),
  so the self-host closure sees the same table.
- The one-line wiring is in `_module_missing` (emit_resolve), the function ALL
  three raise sites already share, so one edit covers both pipelines:

      # last step, after find_spec / search path / resolve() all failed
      try:
          import imports as _imp
          if _imp.is_platform_only(_mn):
              return False          # real module, another platform's build
      except Exception:
          pass
      return True

  Its absence was why `os.py`'s `nt` still refused at the end of THIS round: the
  predicate is inert until the call is added (a file boundary, not an
  unfinished implementation). That call landed later the same day — see the
  second 2026-12-02 entry above.

### Measurement 1 — `os`'s `unable to locate module 'nt'` is the *diagnostic*, not the import

Minimal repro (compiles/refuses in ~2 s through
`compile_to_gimple(src, do_imports=True)`):

    import sys
    _names = sys.builtin_module_names
    if 'posix' in _names:
        x = 1
    elif 'nt' in _names:
        import nt
        x = 2
    print(x)

refuses with `unable to locate module 'nt'` **even when `_names` is a literal
tuple** `('posix', 'errno')`, i.e. even when the branch folds to a constant. It
is raised before any folding, from `_raise_missing_module`, which is called from
THREE eager walkers (measured, one traceback each):

1. **link path** (`fire.py build`, `driver.compile_program` →
   `gimple_codegen.compile_linked` → `_run_pipeline` → `gen_module`):
   `emit_resolve.py:1925` (`import M`) / `1970` (`from M import Y`), inside
   `_register_link_imports`'s nested `scan()` (entered at 2270).
   `scan` recurses into `IfStmt.then_body/elifs/else_body` (2261-2266),
   `While/For/Try` bodies (2267-2268) and **`FunctionDef.body` (2259-2260)**,
   and validates importability on the way in.
2. **closure collector** (`module_gen.py:16827` → `_gmp_compile_imports` →
   `module_shared.py::_collect_import_modules_rec`): records every module named
   by *any* import at any depth, including imports in branches that can never
   run and imports inside function bodies (Python makes those lazy).
3. **`emit_resolve.py:1595`, `_compile_imported_module`**: raises for each
   collected name with no source on the search path — this is the site the
   `do_imports` pipeline hits (traceback: `module_gen.py:10528`).

Two facts that decide the fix, both measured:

- **Suppressing only the diagnostic is sufficient for the
  `if sys.platform == 'win32'` family.** With `_raise_missing_module` patched to
  no-op for `_winapi` only, this probe **builds, links and runs correctly**:

      import sys
      def f():
          if sys.platform == 'win32':
              import _winapi
              return _winapi.OpenProcess(1, 2, 3)
          return 7
      print(f())        # prints 7, rc=0; CPython prints 7

  i.e. lowering already drops that branch (`comptime.eval_const_bool` folds
  `sys.platform`, comptime.py:1914); only the eager scan refuses. That one
  change unblocks `shutil.py:50`, `sysconfig/__init__.py:398`,
  `multiprocessing/{connection,spawn,shared_memory}.py` and
  `multiprocessing/popen_spawn_win32.py:5`. Two shapes are NOT dead-branch
  cases and need the two extra rules below: `sysconfig._init_non_posix` and
  the other function-body `import _winapi` (lazy — Python raises at call
  time), and `asyncio/windows_utils.py:4-8`, which is
  `if sys.platform != 'win32': raise ImportError('win32 only')` followed by a
  module-level `import _winapi` — a platform-EXCLUDED module, for which the
  closure walker should report "not importable on this platform, nothing to
  compile" instead of "missing module".
- **For `os.py` the diagnostic is not the only wall.** With `nt` suppressed the
  same probe builds and links, then dies at run time:

      Unhandled exception: AttributeError: builtin_module_names   rc=1

  `_names = sys.builtin_module_names` is not folded and not readable at run
  time. Measured on this tree: at `_register_link_imports` time
  `gen._comptime_vals` is **empty** and the `if 'posix' in _names` condition
  folds to `CONST_UNKNOWN`, so the branch is emitted and reads the attribute at
  run time. By contrast `print(sys.platform)` works (prints `darwin`) because
  `sys.platform` is a comptime fold (comptime.py:1914-1916), not a runtime
  attribute; `sys.byteorder` is the neighbouring fold (1917-1923). There is no
  `builtin_module_names` provider anywhere in `runtime/`,
  `module_shared._BUILTIN_MODULE_CONSTANTS` (only `os`/`signal`/`FloatLiteral`)
  or the stdlib.

### Measurement 2 — `random`'s `import of '_sha512' is ambiguous`

Repro with two sibling modules, through `fire.py build` itself:

    def f():
        try:
            from moda import thing as x
        except Exception:
            from modb import thing as x
        return x()

Traceback pins the raiser: `emit_funcs.py:3549` in
`_collect_body_import_bindings`, called from `_prescan_func_import_frames`
(`emit_funcs.py:3608`) at `module_gen.py:16166` (`gen_module_impl`). It is NOT
the module-scope `check_module_from_imports`.

Two defects in that one check, and the second is the real false positive:

- imports in **mutually exclusive branches** (`try`/`except`, `if`/`else`) are
  flattened into one sequential binding table (`emit_funcs.py:3564-3582`), so
  the `except` fallback "conflicts" with the `try` arm. Python binds at most one
  of them; CPython's own `random.Random.seed` is this exact idiom
  (`from _sha2 import sha512 as _sha512` / `except ImportError:
  from hashlib import sha512 as _sha512`).
- the function pre-scan compares raw module strings (`_prev_q != q`,
  `emit_funcs.py:3536`) and does **not** use `import_ambiguity._canonical_home`,
  which the module-scope check does use precisely so two spellings of one
  re-exported definition are not a conflict. Whatever lands should route both
  scopes through ONE conflict predicate (CLAUDE.md: one implementation).

### Measurement 3 — `pdb.py:2558` `unable to locate module '__main__'` is a false positive

`importlib.util.find_spec('__main__')` **raises** `ValueError: __main__.__spec__
is None` for any script/`-c` main; `_module_missing`'s `except Exception: pass`
then falls through to "missing". `__main__` is a real module the runtime always
has (`pdb` does `import __main__; __main__.__dict__...`), so this is the same
class as `sys`/`posix` (both of which pass the check). Not on `contextlib`'s path
today (it appeared in the `quopri` closure), listed because it is one line.

### Exact implementation plan (ordered; no design decisions left)

0. `emit_resolve._module_missing`: add the `is_platform_only` last step quoted
   above. One edit, and it covers all three raise sites in both pipelines.
   Measured scope of that edit alone: the `nt`/`_winapi`/`_overlapped`
   refusals go away, which is 1 of `os`'s 2 walls and all of the
   `multiprocessing`/`shutil`/`asyncio`-windows `_winapi` refusals.
1. `emit_resolve.py::_register_link_imports.scan(stmt_list, lazy=False)`:
   - `IfStmt` arm: `_cond = gen._eval_const_bool_state(stmt.condition)`
     (`CONST_TRUE/CONST_FALSE/CONST_UNKNOWN` from `mojo.middle.comptime`) and
     recurse **only** into branches that are not `CONST_FALSE`; the `elif`/`else`
     arms are skipped once a branch is `CONST_TRUE`. Same shape as the existing
     fold-aware lowering in `module_gen.py:21600-21607`.
   - `FunctionDef` arm: `scan(stmt.body, lazy=True)` and pass `lazy` down through
     `while/for/try`; call `_raise_missing_module` only when `not lazy` (Python
     resolves those imports at call time — a missing module there is a runtime
     `ImportError`). Resolution/registration of a *resolvable* module is
     unchanged, so no extern/link behaviour moves.
2. `module_shared._collect_import_modules_rec`: same fold, same `lazy` flag
   (a nested `def`'s imports are not part of this module's import-time closure),
   **and** consult the landed `imports.is_platform_only` in
   `_compile_imported_module` before its 1595 raise. The allowlist is what
   covers `multiprocessing/popen_spawn_win32.py:5`, which has no guard at all:
   the file is chosen by the platform at run time (`multiprocessing/context.py`
   picks `Popen`), so nothing in its own source says it is Windows-only.
   `_compile_imported_module('_winapi')` is then not refused. Whether the
   windows-only BODY then compiles (it does `from subprocess import STARTUPINFO`
   and calls `_winapi.CreatePipe`) is NOT measured — if it does not, the next
   step is a platform-excluded-module rule: `asyncio/windows_utils.py:4-6` is
   `if sys.platform != 'win32': raise ImportError('win32 only')`, so a module
   whose own top-level guard proves it cannot be imported on this host should be
   skipped whole (`(None, [])`) instead of compiled. That detection would live
   in `imports.py` (a `platform_excluded_source(text)` predicate beside
   `is_platform_only`) so the closure walker and `_module_missing` share one
   answer; it is NOT landed, and it is only needed for the files with the guard.
3. `comptime.py`: add `sys.builtin_module_names` to `eval_const` beside
   `platform`/`byteorder`, value = the **compiling process's**
   `sys.builtin_module_names`; gate `_const_foldable` on
   `eval_const(...) is not None` exactly like `byteorder` (comptime.py:1917-1923)
   so the self-hosted binary, whose `sys` has no such name, declines instead of
   dropping a live branch. Then record module-level foldable assignments in
   `gen._comptime_vals` (module_gen's top-level `AssignStmt` arm, next to the
   `ComptimeVarStmt` fold at ~22651) so `_names` is `('posix', 'nt', ...)` when
   `'nt' in _names` is folded. Measured today: `_comptime_vals` is empty and the
   condition is `CONST_UNKNOWN`.
   *Alternative, not preferred:* provide it from the runtime `sys` shim. That
   makes `_names` a runtime tuple (correct answer, dead branch still emitted);
   it is the fallback if (3)'s fold proves self-host-fragile.
4. `emit_funcs._collect_body_import_bindings`: give each compound statement its
   own branch path (e.g. accumulate `(name, qualifier, path)` keys and only
   conflict two bindings whose paths are prefixes of one another / equal), and
   compare via `import_ambiguity`'s canonical home. Keep
   `test_ambiguous_import_diagnostic.py` green: two *straight-line* imports of
   one name are still a conflict, with the same message and notes.
5. `emit_resolve._module_missing`: treat `__main__` as runtime-provided
   (`_mn == '__main__'` → not missing) rather than relying on `find_spec`.

### Regression tests to add with the fix (one home each, all cheap)

- `test_gimple.py` (the file that already owns compiled-vs-CPython cases):
  * dead-branch `import _winapi` inside `if sys.platform == 'win32'` —
    build+run, must print `7` (fails today with `unable to locate module`);
  * the `os.py` head verbatim (`_names = sys.builtin_module_names` +
    `if 'posix' in _names / elif 'nt' in _names: import nt`) — must print
    `posix` (fails today twice: diagnostic, then `AttributeError`);
  * a function-body `import definitely_not_a_module` — pins the `lazy`
    decision so the existing module-level refusal cannot be weakened by
    accident.
- `test_import_missing_module_diagnostic.py`: keep every current case green —
  a module-level `import does_not_exist` must still refuse. **Landed this
  round:** `test_platform_only_module_is_not_a_typo` pins the table
  (`nt`/`_winapi`/... in, `os`/`_json`/typos out); the compile-time cases above
  join it once step 0/1 are wired.
- `test_ambiguous_import_diagnostic.py`: add the `try`/`except` alternative
  case (must COMPILE) next to the straight-line cases (must still refuse).
- `test_module_cache.py` (`modcache`): `__main__` resolves as
  runtime-provided; a typo still refuses.

### What did not land, and why

Every remaining edit (steps 0-5 above) is in `emit_resolve.py`, `module_gen.py`,
`module_shared.py` or `emit_funcs.py`, which this round's file scope reserved
for other lanes (five of those files are in the concurrent c-analyzer round's
uncommitted work). Nothing in `module_loader.py`, `imports.py`,
`import_ambiguity.py`, `fire.py` or `driver.py` can change any of these
outcomes on its own: the three raise sites are `_raise_missing_module`
(emit_resolve) and `emit_funcs:3549`, and the `_comptime_vals`/fold seam is
comptime+module_gen. What an in-scope file CAN own is the *data* those sites
need, which is what did land: `imports.PLATFORM_ONLY_MODULES` /
`is_platform_only` (step 0's predicate). The `_sha512` and `nt` blockers are
therefore **not** "import plumbing", which is what the 2026-12-01 entry assumed.

Order of work for `contextlib` after this: (0) the `_module_missing` wiring
(one edit, `nt`/`_winapi` refusals gone), (1) `_winapi`/`nt` steps 1-3 — the
biggest single reduction in the closure's error list (6+ modules plus `os`),
(2) `_sha512` (step 4), (3) the remaining member-module errors
(`enum`/`unittest.loader` `issubclass(<MojoList *>)`, `quopri`'s
`MojoList *`→`MojoBytes *`, `re`'s dual-kind `code`, `pprint`'s tagged
for-loop target, `ipaddress`'s cpp companions), (4) the three async functions
this doc is named for — still the wall described in the 2026-11-19 entry.

## 2026-12-01 — the file's own refusal is still the three async functions, but the CLOSURE is now the first wall

Re-measured two ways on this tree.

**The module itself** (`compile_to_gimple_with_cpp(src, do_imports=False)` on
`Lib/contextlib.py`): refused for exactly `__aexit__, _exit_wrapper, inner`
("async function(s), declared `async def`"), i.e. the 2026-11-19 list unchanged. So the
async/dynamic-await work described in the entries above is still what stops THIS file.

**The real build** (`fire.py build -o contextlib.out Lib/contextlib.py`): rc=125 and
the failure is now EARLIER than the async gate — four imported modules refuse on their
own grounds before `contextlib.py` is reached:

    # ERROR: compiling imported module 'enum'  — issubclass() argument
      'enumeration' is not a class (statically typed MojoList *)
    # ERROR: compiling imported module 'os'    — unable to locate module 'nt'
    # ERROR: compiling imported module 'quopri'— cannot coerce MojoList * to
      MojoBytes * ('encode_write', quopri.py:60)
    # ERROR: compiling imported module 'random'— import of '_sha512' is ambiguous

plus C++ link-inline companion errors from `ipaddress` (`invalid cast from
'std::function<long long int()>' to 'int64_t'`, a too-many-arguments call to
`ipaddress__BaseNetwork__address_class`).

So the ORDER of work is: (1) the imported-module floor above (its own docs / the
`enum`/`os`/`quopri`/`random` refusals), (2) the `ipaddress` cpp companion errors, and
only then (3) the three async functions this doc is about. `make check` is unaffected —
none of these files is in that bucket — but the doc's "next step" must not be read as
"start with the async-callable value": it cannot be reached until the import closure
compiles.

SPLIT: COMPILE_FAIL_Lib_contextlib_request_for_member_module_in_something_not_a_structure_or_union-part2, COMPILE_FAIL_Lib_contextlib_request_for_member_module_in_something_not_a_structure_or_union-part3 (part1 fixed: variadic async `__aexit__` start-call packing, pinned by `test_asyncio_run_module_scope_regress.py::variadic_aexit_awaited_in_main`)
# COMPILE_FAIL: Lib/contextlib.py — blocked on the async/coroutine codegen (title STALE)

## Status 2026-11-19 -- order-dependence in async-method eligibility fixed; the remaining three are the dynamic-await wall

Landed: `mojo/middle/coro.py::lower` built `_ASYNC_METHOD_NAMES` in ONE
source-order pass, but whether an async method is eligible depends on that
set (`await self.thing.aclose()` is only accepted once `aclose` is a known
compiled async method). A method was therefore judged against only the async
methods defined before it, so `AsyncClosing.__aexit__` (line 389, awaits
`.aclose()`) was refused because `AsyncExitStack.aclose` sits later in the
file. It is now a fixpoint (names only grow, so it terminates). Pinned by
`async_method_awaits_later_defined_async_method` in
`test_gimple_generator_runner.py`. Measured on `Lib/contextlib.py` through
`compile_to_gimple_with_cpp`: the refusal list went from
`__aexit__, __aexit__, _exit_wrapper, inner` to `__aexit__, _exit_wrapper, inner`.

Measured reasons for the three that remain (A3 `_eligible_async*` and
`_async_awaits_ok`/`_await_stmt_ok` in `mojo/middle/coro.py`); all are the same
wall, an `await` of an object whose type is dynamic:

- `_GeneratorContextManager`-async `__aexit__` (line 218):
  `await anext(self.gen)`, `await self.gen.athrow(value)`,
  `await self.gen.aclose()` -- `self.gen` is whatever `func(*args, **kwds)`
  returned (an async generator object of unknown type), plus try/except/else/
  finally with awaits in the handlers.
- `inner` (line 99) / `_exit_wrapper` (line 650): `await func(*args, **kwds)`
  / `await callback(*args, **kwds)` where the callee is a PARAMETER. Even the
  minimal `def mk(cb, x): async def w(): await cb(x)` is refused
  (`_await_stmt_ok` only accepts a known async name, a handle, or a method
  whose name is a compiled async method), and `*args, **kwds` forwarding needs a
  variable-arity call through a function value, which the C ABI of
  `__mgco_<f>_start` (fixed scalar parameters) cannot express.

Next step (needs a design decision, not more probing): a first-class
async-callable value -- a boxed callable whose call takes `(MojoList *args,
MojoDict *kwds)` and returns a coroutine handle, with a matching dynamic
await on a handle of statically unknown kind. Until that exists, contextlib's
async half cannot compile; that is the whole remaining blocker.

## Status 2026-10-29 (third session) — the call-arity defect landed; the doc stays open

Landed (partial, real behaviour change): a call to a coroutine or generator
with a `*args` parameter now packs its positional arguments into the `*args`
list. Before, the packing was missing at every call site:

- `gen(1, 2, 3)` against `def gen(*xs)` passed the arguments flat, a C "too
  many arguments" error. Now packed (`_pack_generator_star_args`,
  `_generator_star_slot` in `mojo/backend_gimple/emit_calls.py`; the method
  site in `emit_methods.py`).
- `await f(1, 2, 3)` / `async for x in f(...)` lowers to `__mgco_<f>_start`,
  which the api registry (keyed by source name) did not find, so it fell
  through to an ordinary call and passed `1` alone, silently. Now resolved by
  the api's `base` (`_generator_api_for_start_symbol`).
- The `*args` local was declared `int64_t *xs` (the raw parameter name keeps
  its star, which the C emitter reads as a dereference), so the packed list
  was never read. Fixed in the coroutine prologue (`_local_param_name`,
  `mojo/middle/coro.py`).
- The `*args` element kind now comes from the call-site contract (a
  `('list', kind)` per trailing positional, `_visit_call`), so `str` and
  `double` elements are stored and read with their own accessors.

Regression cases: `run_star_args_call_tests` in
`test_gimple_generator_runner.py` (7 cases). On a clean HEAD export all 7
fail; on this tree all pass. `test_gimple_generator_runner.py` 280/280 and
`test_gimple_async_runner.py` 39/39.

The doc's own step-0 shape now gives the right answer under the default
A3 backend: `async def __aexit__(self, *exc_details)` awaited with three
arguments returns `len(exc_details) + self.n` (`103`, pinned by
`star_args_async_method_aexit_shape`). The arity defect this session filed is
therefore fixed for generators, methods and the await/async-for paths.

NOT verified and NOT done:

- `Lib/contextlib.py` itself was NOT re-built. **Verified 2026-11-17**: it DOES
  still refuse on the default path -- `python3 fire.py build Lib/contextlib.py`
  exits 1 -- but with a DIFFERENT gate than the one recorded here. The
  refusal is now the plain async one:

      RuntimeError: cannot compile module: function(s) __aexit__, __aexit__,
      _exit_wrapper, inner (async function(s), declared `async def`) -- this
      codegen compiles every function into a single straight-line C function
      and has no suspend/resume state-machine transform for generators, nor an
      event loop / suspend-resume codegen for async functions, yet

  not `*args/**kwargs parameters not supported for compiled async functions`.
  So the legacy cpp gate is gone from this path and the shape that stops the
  module is simply `async def` -- which is the same wall as every other
  COMPILE_FAIL_* file here. (The build also reports `unable to locate module
  'nt'` while resolving the import closure; that is a separate module-path
  matter and is not what stops it.)
- Element typing for the `*args` body is still wrong in two ways, both
  separate defects, filed:
  the int-element list-param loop target typed `char *` (arithmetic on an int
  element read a pointer; now fixed, doc deleted), and
  a `str` or `double` element yielded as an int (that filing's fix
  `10ee514eb` deleted its doc). Neither blocks the packing, but
  any `contextlib` body that does arithmetic or yields a loop element over a
  `*args` parameter will hit them. The contextlib bodies have not been probed
  for that.
- `__aenter__` returning a non-scalar value (the other half of the 2026-10-29
  plan below) is untouched.

## Status 2026-10-01 — re-measured, unchanged, and the two causes are now bounded separately

Fresh `python3 fire.py build Lib/contextlib.py`
on this tree: **exit 1**, and the refusal names exactly the two functions and
the two per-function reasons the 2026-09-30 entry recorded:

```
cannot compile module: function(s) __aexit__, __aexit__, _exit_wrapper, inner
(async function(s), declared `async def`) -- ... Unsupported shape(s):
  __aenter__: every `return` must carry a scalar value
  __aexit__ : *args/**kwargs parameters not supported for compiled async functions
```

Nothing moved, and nothing in this session's work touched
`mojo/backend_gimple/cpp_async.py`'s async eligibility gate.

The title remains STALE (the `request for member '__module__'` error it is
named after stopped being this file's blocker long before 2026-08-06, as this
doc's own history says); it is kept rather than renamed because the bug — this
file does not compile — is real, and a doc whose title is wrong is still worth
more than a doc that has to be re-found.

### What is actually needed, sized

Both causes are in `cpp_async.py`'s coroutine codegen, and they are
independent, which the single refusal message hides:

1. **`__aenter__` returning a non-scalar.** An async context manager's
   `__aenter__` must return something. The coroutine's promise slot is
   typed by `_generator_yield_ctype`'s scalar lattice, so there is nowhere to
   put a `MojoAsync *` or a `MojoList *`. Fixing it means a BOXED return slot
   plus dynamic read-back at every consumer — the same
   `_actual_types`-vs-static-type problem as
   `identifier-field-key identity`, one level up.
2. **`*args`/`**kwargs` in a coroutine frame.** `_exit_wrapper` and
   `__aexit__` take them, and the frame has fixed slots. This is genuinely a
   new capability (a variable-arity coroutine), not a missing branch.

Neither is a narrow fix; neither is related to imports, decorators or symbol
qualification, which is what this doc was originally filed under.

## Status (2026-09-30 — rewritten; not an import-qualifier bug, not attempted)

Its current blocker is NOT an import/qualifier problem and not the one
in the title: it is the async/coroutine codegen. The refusal is raised from
`mojo/backend_gimple/module_gen.py`'s async-function eligibility gate
("cannot compile module: function(s) ... (async function(s), declared
`async def`)"), and the per-function reasons are emitted verbatim by
`mojo/backend_gimple/cpp_async.py` — `__aenter__`: "every `return` must
carry a scalar value" (line ~1878) and `__aexit__`: "*args/**kwargs
parameters not supported for compiled async functions" (line ~1616). Both
are still exactly those two messages in the current tree.

That is: non-scalar `__aenter__`-return boxing/type-erasure plus
variadic `__exit_wrapper` parameters in the C++20 coroutine frame — a
genuinely large feature, and not in the decorators/import-qualifiers area
this doc was filed under. Filed here originally for a `request for member
'__module__'` GCC error that stopped happening long before 2026-08-06 (the
title and the original note are STALE, as the 2026-08-06 entry below
already said); the accumulated "re-verified unchanged" entries after that
are what a `bugs/` entry is supposed to stop being, so they are gone.

**Next step** (unchanged in substance, now stated once): extend
`cpp_async.py`'s coroutine codegen to box non-scalar `__aenter__` returns
and to carry `*args`/`**kwargs` in the coroutine frame. Nothing about
imports, decorators or symbol qualification is involved.

## Status 2026-10-29 (second session) — trigger not yet isolated; regression test withdrawn

The earlier 2026-10-29 entry's `test_contextlib_async_regression.py` was a
tautology: it built the refusal string itself and asserted substrings of that
literal, so it could never fail and proved nothing about the compiler. It is
deleted. Nothing in this session changed `mojo/backend_gimple/`.

What this session measured:

- In-process `gimple_codegen.compile_to_gimple_with_cpp` ACCEPTS each of these
  without refusing (`.tmp`-only probes, not committed):
  - `async def __aenter__(self) -> String: return "hi"` in a struct
    (called and uncalled);
  - `async def __aexit__(self, *exc_details): pass` in a struct (called and not);
  - `async def f(*args): pass` (called and not).
  So the two refusals in `cpp_async.py` (~1921 and ~1652/2891) are NOT reached
  through that entry point for these shapes. Do not treat `compile_to_gimple_with_cpp`
  acceptance as evidence the shapes compile correctly: it is the same
  silent-eager-execution entry point `test_gimple_async_runner.py` documents.
- The refusal that matters is raised by `mojo/backend_gimple/module_gen.py`
  ~line 11190 (`cannot compile module: ...`), which runs only on the
  `relaxed_imports=False` path of a whole-module compile. The tiny `fire.py build`
  repros built fine, but a combined repro (`fire.py build` of a file with
  `async def __aenter__`, `__aexit__(*exc_details)`, and `async def f(*args)`
  all called) pulled in the stdlib dylib build, which fails on unrelated
  `mojo_raise_zero_division` goto errors in `std/benchmark/*.mojo`
  (`benchmark.mojo:218`, `_progress.mojo:85`, `span.mojo:916`). That build finished with exit 1 and
  NO `cannot compile module` line, so the module_gen refusal was not hit. Its
  real error is a C arity mismatch at the call site: `.tmp/repro/called.mojo:510:9:
  error: too many arguments to function '__mgco_Box___aexit___start'; expected 2,
  have 3` -- a call `await b.__aexit__(1, 2, 3)` to a `*exc_details` async method
  is lowered with the caller's three arguments against a 2-parameter start
  function. This is a separate defect, filed here because it is on the same
  variadic-async path: a call site to a variadic coroutine must pack the extra
  arguments the same way the callee's frame does. Start by reading the
  `__mgco_..._start` emission in `cpp_async.py` and the call lowering that
  supplies its argument list.

Next step (exact, in order):
0. Minimal reproducer for the arity defect above is `Box` with
   `async def __aexit__(self, *exc_details)` called as `await b.__aexit__(1, 2, 3)`.
1. Find the minimal refused shape through the `module_gen.py` path: call the
   module generator directly on the source (not `fire.py build`, which drags in
   the stdlib dylib), on a copy of `Lib/contextlib.py` reduced one function at a
   time, and bisect until the refusal message is produced by one function. Record
   the minimal source in this doc.
2. Only then write the regression test: it calls that same entry point on that
   minimal source and asserts the refusal is ABSENT. It must fail before the fix.
3. The fix itself is still the two `cpp_async.py` extensions described in the
   2026-10-29 plan below (boxed non-scalar `__aenter__` return; variadic
   `*args`/`**kwargs` in the coroutine frame). Neither is started.

## Status 2026-10-29 — planning/design round (first session; plan still valid in substance)

Implementation plan (ordered):
1. `cpp_async.py`: add boxed-return branch in `_generator_yield_ctype`-related scalar lattice, emitting a `MojoAsync*` / box slot for `__aenter__`, with read-back at every consumer.
2. `cpp_async.py`: extend coroutine frame slot table to carry `*args`/`**kwargs` (variable-arity), updating `_exit_wrapper` frame init.
3. After (1)+(2), rebuild and verify `Lib/contextlib.py` compiles clean; then delete this doc with `python3 tools/dangling_doc_refs.py --ratchet`.

## Repro (this session)

`python3 fire.py build Lib/contextlib.py` still
exits non-zero. Refusal reproduced verbatim:

```
cannot compile module: function(s) __aexit__, __aexit__, _exit_wrapper, inner
(async function(s), declared `async def`) -- this codegen compiles every function
into a single straight-line C function and has no suspend/resume state-machine
transform for generators, nor an event loop / suspend-resume codegen for async
functions, yet, so these cannot be represented as compiled C without emitting
silently wrong or broken code; falling back to interpreting this module from
source instead
```

Blocker unchanged: async/coroutine codegen. No code change attempted this session.

## 2026-12-03 (this session) — typing.py runtime class creation wall resolved

`Lib/typing.py`'s `type.__new__(NamedTupleMeta, 'NamedTuple', (), {})` wall
(`CODEGEN_enum_runtime_class_creation`'s metaclass-variable arm) is fixed in
`mojo/backend_gimple/emit_calls.py::_lower_type_new`: static-class runtime
metaclasses `NamedTupleMeta` / `_TypedDictMeta` are now accepted alongside the
`EnumType`/`EnumMeta` family. Measured: `test_runtime_class_creation.py` 30/0
PASS (all metaclass / `type.__new__` cases), `test_enum_desugar.py` PASS,
`test_gimple.py` green, `test_link_mode.py` 57/0.

The remaining wall in `contextlib.py` is the async/coroutine codegen for
`__aexit__` / `_exit_wrapper` / `inner` (see the 2026-10-29 plan above): the
`cpp_async.py` boxed non-scalar `__aenter__` return plus variadic
`*args`/`**kwargs` in the coroutine frame, neither started.
