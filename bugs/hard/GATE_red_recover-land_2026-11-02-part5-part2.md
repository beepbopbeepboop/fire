SPLIT: GATE_red_recover-land_2026-11-02-part5-part2-part2 (part1 — the function-scoped sibling `STDLIB_PATH` weak stub — is fixed and its doc deleted; the imported-global accessor pass now covers function-scoped `from` imports and `module_loader.py` exports annotated scalar globals; the stage1 closure dump re-measure is the integrator's gate)

# Restore bootstrap stage2/stage3 dump jobs (replan part 2 of 5)

## Goal

With `bootstrap-stage1-transitive` green, make the bootstrap dump/compile chain that depends on it pass: `bootstrap-stage2-cc`, `bootstrap-stage2-dumps`, `bootstrap-stage2-transitive`, `bootstrap-stage3-dumps`, and `bootstrap-stage3-transitive`.

This is a follow-up replan part of `bugs/hard/GATE_red_recover-land_2026-11-02-part5.md` and depends on part 1 establishing a complete stage1 closure. The jobs must pass on their real outputs with the existing reject/expectations in `tools/suite.py` unchanged.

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
