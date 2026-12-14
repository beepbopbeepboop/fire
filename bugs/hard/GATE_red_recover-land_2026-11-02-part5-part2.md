SPLIT: GATE_red_recover-land_2026-11-02-part5-part2-part2 (part1 — the function-scoped sibling `STDLIB_PATH` weak stub — is fixed and its doc deleted; the imported-global accessor pass now covers function-scoped `from` imports and `module_loader.py` exports annotated scalar globals; the stage1 closure dump re-measure is the integrator's gate)

# Restore bootstrap stage2/stage3 dump jobs (replan part 2 of 5)

## Goal

With `bootstrap-stage1-transitive` green, make the bootstrap dump/compile chain that depends on it pass: `bootstrap-stage2-cc`, `bootstrap-stage2-dumps`, `bootstrap-stage2-transitive`, `bootstrap-stage3-dumps`, and `bootstrap-stage3-transitive`.

This is a follow-up replan part of the `GATE_red_recover-land_2026-11-02-part5` filing (deleted with its fix `8d17f3461`) and depends on part 1 establishing a complete stage1 closure. The jobs must pass on their real outputs with the existing reject/expectations in `tools/suite.py` unchanged.

## Acceptance

- `python3 tools/suite.py bootstrap-stage2-dumps` and `python3 tools/suite.py bootstrap-stage3-dumps` each complete with a PASS verdict in `build/suite.log`, with their declared dependencies satisfied by the same run chain.
- No job is made green by an `expect=` marker, a skip, or a narrowed reject regex.

## Done when

File: `tools/suite.py` (registry entry for `bootstrap-stage3-dumps`; the job is the test)
Command: `python3 tools/suite.py bootstrap-stage3-dumps`

## Status 2026-12-13 (partial: stage1 closure stub-free, stage2-cc links; stage2-dumps still red on two items)

Landed this round (stage1 half of the goal, plus the stage2 link):

1. **Stage1 closure is stub-free.** The Python `--dump-full` of `fire.py`
   completes with zero weak stub definitions (was: `_run` and
   `__mgco_contextlib_w_start`, both from the Dec-10 contextlib host shim
   inlined via `build_stdlib_dylib.py`). `bootstrap-stage1-transitive`'s
   `disabled=` marker and gate doc are removed in this commit; the job
   is the manual dump-full run (memcap peak 15.0 GB, no closure line).
   Fixes:
   - `mojo/middle/coro.py`: A3 eligibility now refuses a bare-name await
     callee that the function itself binds (parameter/local callable
     VALUES, `_bare_await_callee_refused`), refuses await/async-for
     callees that are module async defs the stack-switch fixpoint did
     not claim (backend coherence — the caller would drive a C++ unit's
     frame with `__mojo_gen_*`), refuses `async with` over an unclaimed
     manager pair at eligibility instead of raising mid-lowering, claims
     top-level async fns in the same fixpoint as methods, and claims
     `__aenter__`/`__aexit__` only as a pair
     (`_async_cm_sibling_eligible`, also in the lowering loop).
   - `mojo/backend_gimple/cpp_core.py`: the captured-callable statement
     arm now declines starred calls (`callback(*args, **kwds)`) to the
     packing expression path instead of refusing the whole async unit
     over the scalar check — the shim's `AsyncExitStack.callback` nested
     `_run` now registers and materializes via `make_closure`.
   - `mojo/middle/itcursor.py` (+ callers in emit_calls/emit_exprs/
     emit_loops/emit_methods/emit_stmts): `has_cursor` predicate replaces
     every `cursor_for(...) is not None` test. In the compiled binary
     `cursor_for` returns the None BOX cast to `MojoDict *`, so the
     pointer test was always true and `len(args)` on any plain local
     raised `KeyError: 'full'` in `remaining()` — the stage2 dump of
     `fire.py` died there (minimal repro: `def f(args: list): return
     len(args)`).
2. **Stage2-cc links with the C++ companion.** `--dump-full` writes the
   joined companion text beside the `.ci` (`fire_gen.cpp`, via
   `compile_to_gimple_parallel_frozen(companion_out=...)` in
   `gimple_codegen.py`, written by `fire.py`); `make stage2/mojo`
   compiles it and `runtime/fire_async_runtime.cpp` with g++ and links
   with the g++ driver (two-step: a one-shot g++ invocation compiles the
   runtime `.c` sources as C++). `tools/suite.py`'s stage2-cc artifact
   inputs gained both files. Measured: `stage2/mojo` builds and runs.
3. **Runtime totality guards** (`runtime/fire_runtime.c`):
   `mojo_is_tuple` no longer dereferences non-list words (compiled
   `isinstance(x, (list, tuple))` evaluates it on every word; a line
   number segfaulted `_fwl_collect` at addr 0xc1), and
   `_kinds_row_for_write` no longer dereferences synthetic addresses
   for its mirror bit (Dec-12 `kinds_table` segfault) — both gated on a
   live MojoList-sized heap block. Pins in `test_ptr_registry.py`
   (`test_is_tuple_on_non_list_words`; tripwire header assert 40->48 B
   for the Dec-12 flags word).
4. **Stale sig row**: `_SELFHOST_SIGS['jit_compile_and_execute']` declared
   6 parameters against the definition's 7 (`gcc_extra_flags` joined
   fire.py's signature after the row was written) — stage2-cc's
   "conflicting types" error. Row fixed; arity pinned in
   `test_gimple.py::test_handwritten_selfhost_signature_tables_match_the_source`.

Verified this round: `test_await_callable_param.py` 12/12 (incl. three
new default-backend emission pins), `test_await_captured_callable.py`
9/9, `test_codegen_contextlib_aexit_asyncgen.py` 6/6,
`test_ptr_registry.py` boxedstr 4/4 + kinds_table 4/4,
`compile_stdlib.py` 610 passed / 0 failed (peak 1.5 GB; the suite run's
`stdlib-syntax` RESOURCE at 4.1/4.0 GB was a load artifact — standalone
peak is 1.5 GB), `suite-self-test` PASS (censuses/Makefile registry
checks), manual stage1 dump-full clean, `make stage2/mojo` links.

Remaining (this doc stays open; `bootstrap-stage2-dumps` keeps its
`disabled=` marker and gate doc, whose Status carries the detail):

- `bootstrap-stage2-dumps:fire.py`: compiled binary fails with a
  generator-expression capture refusal in defs 8-19 (only candidate:
  `_first_input_index`'s `next((i for i in range(1, len(argv)) if ...))`
  capturing the `argv` list parameter) and, in the full file,
  `object is not subscriptable` (defs 20-39, not yet bisected).
- `bootstrap-stage2-dumps:myinterpreter.py`: `object is not an
  iterator`; prefixes through def 40 are clean.
- `bootstrap-stage2-transitive`/`stage3-*` therefore still cannot run
  green; the Done-when command above is not yet met.

Next steps, in order: bisect fire.py defs 20-39 and myinterpreter.py
past def 40 with prefix dumps under one memslot session (recipe in this
round's Status on the gate doc); fix each compiled-only divergence in
the reference codegen (each fix costs a stage1 dump + relink cycle to
verify in the binary); then run the Done-when command. Also open:
sync `ExitStack.callback`'s nested `_run` still drops `*args`/`**kwds`
captures in the GIMPLE lift (silent wrong args, no stub — pre-existing
since the shim landed Dec-10, not a bootstrap blocker).

## Status 2026-12-13 round 2 (integration pre-check vs a20bu2, measured)

Sibling lane a20bu2 landed the same stage-1 outcome by the dyn-call
construction mechanism (`_scan_callable_word_vars` + ordinary-call handle
construction in `_await_drive_stmts`, commit 8d17f3461, on master via
stack-10). Pre-check in temp worktrees (removed after measurement):

- Order A (this branch's 7d69766d5 + cherry-pick 8d17f3461): textual
  conflicts only in test_suite.py census prose (lists identical) and
  part5.md modify/delete; coro.py auto-merged. Semantics CONFLICTED:
  bu2's stackswitch pins went 1/8 (link failures) because my
  eligibility refusal routes callable-word awaits to the C++ backend,
  whose companion a single-.ci build does not link. My pins stayed
  12/12-class (emission-level only).
- Order B (8d17f3461 + cherry-pick 7d69766d5): same sole conflict
  (test_suite.py prose); coro.py byte-identical to order A (same md5),
  so pin behaviour is order-independent.
- Composition (now in this branch's coro.py): my bound-callee refusal
  exempts names with callable-word evidence (`_scan_callable_word_vars`
  computed once per function in `_async_awaits_ok`/`_async_for_ok`).
  Re-measured in the order-A tree with the exemption: bu2 gimple pins
  8/8, captured-callable 9/9, imported-class-ctor 1/1, and
  test_await_callable_param 10/12 — the 2 failures are my
  default-backend emission pins encoding the refusal-only routing
  (cpp externs); updated to the composed expectations (defined-callee
  trampolines, no word stub, no _mojoasync_ externs for those shapes).
  Verdict for the landing stack: mechanisms compose iff the refusal
  yields to evidence; bu2's dyn construction owns callable-word
  callees, my refusal+coherence owns evidence-less bound callees,
  unclaimed module callees and lone __aenter__/__aexit__ halves.

## PARKED 2026-12-13 (owner directive; resume from here)

Cold-resume state. Claim `a20bv-gate-red-recover-land-` (registered by
parent for 24h; not released/renewed by me). Worktree
`work/a20bv-gate-red-recover-land-`,
branch `work/a20bv-gate-red-recover-land-`. Commits on it:
`7d69766d5` (round 1 partial: stage1 stub-free + stage2-cc companion
link + stage1-transitive re-enable; full inventory in the 2026-12-13
Status above), `146685319` (round 2 checkpoint: bu2 composition, see
below), then this park commit (doc move alone). Temp integration
worktrees a20bv-integA/integB were removed after measurement (their
detached commits b921fa738/887340946 discarded; the exemption patch
they carried is in 146685319).

Round-1 mechanisms (in 7d69766d5, do not re-litigate): A3 eligibility
refusals + backend coherence fixpoint + __aenter__/__aexit__ pairing
in `mojo/middle/coro.py`; cpp starred-call decline in `cpp_core.py`;
`has_cursor` predicate in `itcursor.py`; dump-full companion sidecar
(`fire_gen.cpp`) + two-step g++ link in `Makefile` stage2/mojo;
`_SELFHOST_SIGS` jit arity fix; `mojo_is_tuple`/`_kinds_row_for_write`
allocation guards in `runtime/fire_runtime.c`.

Integration vs a20bu2 (8d17f3461, on master via stack-10) — MEASURED
this round in temp worktrees: textual merge clean both cherry-pick
orders except test_suite.py census prose (final lists identical) and
part5.md modify/delete; merged coro.py byte-identical both orders.
Semantics conflicted before composition: my refusal routed
callable-word awaits to C++ and bu2's stackswitch pins went 1/8
(single-.ci link failures on companion externs). Composition (in
146685319): `_bare_await_callee_refused` exempts names with
callable-word evidence (`_scan_callable_word_vars`, computed once per
function in `_async_awaits_ok`/`_async_for_ok`); bu2's dyn handle
construction in `_await_drive_stmts`/`_async_for_drive_stmts` owns
evidence shapes. Re-measured composed: bu2 gimple pins 8/8, captured
9/9, imported-ctor 1/1, mine 10/12 (2 default-backend shape pins
updated to composed expectations in 146685319). Landing-stack map:
conflicting loci are exactly `_bare_await_callee_refused` +
`_await_bound_names` (mine) vs `_CALLABLE_WORD_VARS` population in
`_lower_one_async(_gen)` (bu2's); compose by evidence exemption as
landed here. bu2's own landed commit observed suite
`bootstrap-stage1-transitive` PASS (1122.1s) on master — that is
bu2's measurement, not this lane's.

Stage2-dumps remainders (bisects measured on the round-1 stage2
binary in this worktree; note main coro.py has since gained the bu2
composition — redump+relink before trusting new stage2 measurements):

- fire.py defs 8-19 genexp: CONFIRMED `_first_input_index` (def 16):
  prefix through def 15 dumps clean, through def 16 fails, and the
  single-function probe fails identically:
  `generator expression could not be compiled into a generator:
  __genexp_0`. Minimal probes (stage2 `--dump`): FAIL — `next()` over
  a genexp over `range(...)` in all variants tried (list-param capture
  g1, scalar capture g2, and even NO capture g5
  `next((i for i in range(3) if i > 1), 0)`); PASS — genexp over a
  local list (g3), hand-written generator (g4), plain for-loop (g6).
  So the failing shape tracks the pure-iter-call outer iterable
  (`range(...)`, the desugar's capture_outer/inline path in
  fire_compiler `_GenexpDesugarer.desugar`) more than captures per
  se. Next: read `_verify_desugared_genexps` inputs and the generator
  eligibility/canonicalization of `__genexp_0` in the compiled path
  (probe files were `.tmp/a20bv/genexp/` in this worktree; shapes are
  recorded above — regenerate them, .tmp is scratch).
- fire.py defs 20-39: `object is not subscriptable` on the full file;
  NOT bisected yet.
- myinterpreter.py: `object is not an iterator`; prefixes through
  def 40 clean, later bisect session was memcap-killed before the
  verdict — NOT bisected yet.
- Unverified-by-design this round: sync `ExitStack.callback` nested
  `_run` dropping *args/**kwds captures (noted in round-1 Status);
  user-program `async with` over the shim in default env hits
  pre-existing cpp gaps (sync fn value as callback arg).

Suite-level stage1 verification state: NO suite PASS claimed by this
lane. Round 1's suite run was killed by me at 77 min in the memslot
queue (2/46: suite-self-test PASS, stdlib-syntax RESOURCE load
artifact); manual exact-command dump-full passed clean (twice), and
standalone `compile_stdlib.py` was 610/0 at 1.5 GB peak. On resume,
run `python3 tools/suite.py bootstrap-stage1-transitive` with a
generous timeout when the queue admits it honestly.

Exact next steps on resume: (1) fix the genexp-over-range locus with
build+RUN pins vs CPython (minimal shapes above); (2) bisect fire.py
defs 20-39 and myinterpreter.py past def 40 by def-prefix dumps on the
recompiled stage-2 binary (one memslot session per file, recipe in
the gate doc Status); (3) fix each locus with pins; (4) per fix batch:
stage1 redump + `make stage2/mojo` relink, then stage2-dumps items;
(5) Done-when `python3 tools/suite.py bootstrap-stage3-dumps` — on
green, remove stage2-dumps `disabled=`, delete
`bugs/gate-bootstrap-stage2-dumps.md` (it stays at that path until
then; not moved by this park), sync censuses, run the ratchet.

## Status 2026-12-13 round 3 (a20n80, branch work/a20n80-gate-red-recover-land-2026-11: reference measurements + pins landed; stage2 locus not yet isolated — admission)

Doc moved xhard->hard in `71afaa84e`. Pins landed in `ebb18d349`
(`test_gimple_runner.py::test_genexp_over_range_next_shapes_match_cpython`,
3 cases vs CPython, PASS 3/3 compiled-twin here; interpreter twin
verified on the list-param shape). No compiler code changed this round:
the genexp locus was NOT isolated, and landing a guessed fix was
rejected — four candidate loci were eliminated with evidence instead
(below), which is the measurement this round contributes. A manual
stage1 dump (memslot gb30) was queued behind 5 tickets at
115.3/120 GB system use and never admitted within the slice; the
ticket was withdrawn so it does not hold the queue. Stage2
re-measurement therefore remains the integrator's first step.

Reference-level measurements (this round, minimal shapes regenerated
from the PARKED record):

- Interpreter (`fire.py run`) and CPython agree on all six shapes
  (list-param capture, scalar capture, no-capture over `range(3)`,
  local-list genexp, hand-written generator, plain for-loop): all
  print `2`.
- Reference `--dump`: the three desugared shapes (list capture,
  scalar capture, no capture) exit 0 with `__mgco___genexp_0_*` in the
  `.ci` (stack-switch claimed); the local-list genexp is not desugared
  (no `__genexp_`); the hand-written generator carries no
  `__genexp_` either. So at reference level every shape works; the
  refusal is compiled-binary-only, as parked.
- The exact `_first_input_index` structure
  (`next((i for i in range(1, len(argv)) if argv[i].endswith('.py')),
  len(argv))`) prints identically under CPython and the interpreter
  (`2`, `1`).

Hypotheses eliminated (each checked in the reference-compiled C or by
a reference-compiled probe binary, not by reading alone):

1. Sparse-kwargs misalignment of the synthesized `FunctionDef(...)`
   in `_GenexpDesugarer.desugar` — DEAD. The reference lowering of
   that call is alloc + by-name field stores
   (`->is_generator = ...` at the desugar site in the dumped
   `fire_compiler.py` C), and a reference-compiled probe constructing
   a dataclass with skipped `default_factory` fields binds every
   kwarg to its named field, compiled output identical to CPython.
2. NULL `default_factory` fields on the synthesized node — DEAD.
   `_init_FunctionDef` in the generated C initializes every
   default_factory field (empty list/dict) and scalar defaults;
   the probe above appends to a skipped field's list/dict compiled
   and gets distinct per-instance containers, CPython-identical.
3. `_verify_desugared_genexps` false-negative in compiled execution
   (the `_as_str`/f-string needle path) — DEAD as written. Its
   compiled form unwraps the boxed string element via
   `mojo_box_int` to the `char *`, builds both needles by
   `mojo_str_cat`, and tests with `mojo_str_contains`; the stage2
   error itself prints `__genexp_0` correctly, so `_vname` is right
   and the needles are found absent because they ARE absent: neither
   backend emitted the symbols.
4. `genexp_body` node construction — DEAD. Its compiled form stores
   `ForStmt.target/iterable/body/is_async`, `IfStmt.condition/
   then_body`, `YieldExpr.value` by name, all fields passed.

Remaining suspects, ranked (all in compiled execution of the
desugar->coro hand-off; the integrator's instrumentation below
separates them):

- (a) `desugar_genexps`' insertion of the hoisted def into `stmts`
  (`stmts.insert(ins, hfn)`, compiled list insert): `_verify`'s name
  list proves the hoisted list was populated; insertion into the
  module list is unproven compiled. If the insert is lost, coro
  never sees `__genexp_0` and both backends decline by absence.
- (b) A coro pre-pass in compiled execution dropping/rewriting the
  synthesized def before the main lowering loop:
  `_lower_escaping_generators`, `_specialize_mixed_generator_callers`,
  `_lift_capture_free_nested_scopes` all run before eligibility.
- (c) `_eligible`/`_generator_value_kind`/`_static_env` compiled:
  `_walk(fn)` over the synthesized body (ForStmt->IfStmt->ExprStmt->
  YieldExpr via `_ast_field_names`/`_mojo_dispatch_fields`) failing
  to bind the loop target's kind, returning `(None, why)` — shared
  by the stack-switch and C++ eligibility reads, matching the
  both-decline symptom.
- (d) `_lower_one` compiled on the synthesized body
  (`_deep_copy_stmt`/`_rewrite_stmts`).

Exact integrator steps, in order:

1. Admit one manual stage1 dump + relink (recipe used here:
   from `stage1/`, `PYTHONPATH=..` memslot gb30 + memcap 30 around
   `python3 ../fire.py --dump-full ../fire.py`, then
   `make stage2/mojo`). Confirm stage2 `--dump` of the no-capture
   shape still raises the `_verify` refusal.
2. Instrument temporarily (scratch copy or revert after): print
   statement names+`is_generator` after `desugar_genexps` inserts;
   again at `coro.lower` entry and after each pre-pass; and the
   `_eligible` `(ok, why)` verdict plus the C++ unit's refusal
   reason for `__genexp_0`. One stage1+stage2 rebuild with prints
   separates (a)/(b)/(c)/(d) in a single run of the three pin shapes.
3. Fix at the locus the prints name; keep the three `ebb18d349` pins
   green reference-side, and require the same shapes under stage2
   `--dump` to exit 0 with `__mgco___genexp_0_` in the `.ci`
   (or `_mojogen___genexp_0_` in the companion on dump-full).
4. Then the PARKED remainder unchanged: bisect fire.py defs 20-39
   (`object is not subscriptable`) and myinterpreter.py past def 40
   (`object is not an iterator`) by def-prefix dumps on the rebuilt
   stage2, fix each locus the same way, per-fix-batch redump+relink,
   and finally the Done-when command. On green: remove stage2-dumps
   `disabled=`, delete `bugs/gate-bootstrap-stage2-dumps.md`, sync
   censuses, run the ratchet.

Verified this round: the 3 new pins PASS (compiled vs CPython,
3/3, 0 timeouts); `test_regress_desugared_genexp_names_stale.py`
PASS; interpreter twin on the list-param shape matches CPython.
No compiler-source file was touched, so no stdlib-compile verdict
is claimed; the suite stdlib steps are unaffected by a test-only
change and were not run (memslot queue full — see above).
