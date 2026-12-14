SPLIT: GIR_selfhost_worklist-part2-part3-part1, GIR_selfhost_worklist-part2-part3-part2, GIR_selfhost_worklist-part2-part3-part3, GIR_selfhost_worklist-part2-part3-part4

# GIR self-host worklist part 2 part 3: the tuple-slot spread arm of `lower_call_args`

Split from `GIR_selfhost_worklist-part2` (hard). `funcs/28` crashes the self-hosted compiler with
`object is not subscriptable`, and the one-pair path of `lower_call_args` is the named suspect.
Its spread arms are tuple-slots (this part), list/tuple-literal (part 2) and unknown-arity (part 1);
the `**` family is part 4. This part takes the tuple-slot arm,
`mojo/backend_gimple/emit_calls.py:13168-13175`, which turns a value with a per-slot type record
(a tuple literal, a tuple variable, or a call whose `-> tuple[...]` annotation is known) into one
pair per slot.

The other arms are separate parts and must not be touched here:
`GIR_selfhost_worklist-part2-part1.md` (unknown-arity `*x`, `emit_calls.py:13197`),
`GIR_selfhost_worklist-part2-part2.md` (list-literal spreads, `emit_calls.py:13184-13193`), and
`GIR_selfhost_worklist-part2-part4.md` (the `**dict` binder, `emit_calls.py:331`).

## Goal

Make `funcs/28`'s tuple-literal spread call compile and run under the self-hosted compiler with
CPython's stdout and exit code — `add3(*(1, 2), 3)` — together with the two neighbours of that
arm: a tuple VARIABLE spread (`t = (1, 2, 3); print(add3(*t))`) and a spread of a call returning a
tuple (`def pair(): return (1, 2)` / `print(add3(*pair(), 3))`).

## Measured (2026-12-10, this worktree)

- The reference path is correct and is the oracle: all three shapes are `SAME` under
  `python3 fire.py run` against `python3`, and `funcs/28` itself exits 0 with CPython's output.
- The arm resolves the value's arity and slot types from `gen._tuple_slot_types` (line 13168) or,
  failing that, from the callee's `-> tuple[...]` annotation via `_annotated_call_slots`
  (`emit_calls.py:13052`, called at 13170), then lowers each slot with `_tuple_elem_value`
  (line 13173).
- `_tuple_elem_value` (`mojo/middle/loops_shared.py:41`) is the one function that knows a
  call-returned tuple is an `int64_t` BOXED HANDLE and not a `MojoList *` (its own docstring says
  so). This arm is therefore the only place where a boxed tuple handle becomes element pairs, and
  the only arm whose emitted C can carry a `mojo_list_get_int` read of a boxed handle.
- There is no self-hosted binary in this worktree; building one is ~15 min / ~10 GB
  (`tools/selfhost_probe.py`), an integrator job for a light worker.
- The worklist measured the crash on mojoc43; this worktree cannot re-measure it, so which arm
  fails is still unconfirmed.

## Acceptance

- The three shapes above are OK under the self-hosted binary (probe verdict OK, exit 0, CPython's
  output), and `funcs/28` is OK once parts 1, 2 and 4 also cover their arms.
- The doc records which shape fails and, for a call-returned tuple, whether the value is read as
  the boxed handle `_tuple_elem_value` documents or as a plain list pointer — measured on the
  binary, not inferred.
- Reference behaviour is unchanged: the three shapes still print CPython's output under
  `fire.py run`.

## Done when

New test `test_gir_selfhost_worklist_part2_part3.py` (added by this part). It writes the three
shape programs into a scratch directory, asserts `python3 fire.py run` on each equals `python3` on
the same file, then runs `tools/selfhost_probe.py probe <SELFHOST_OUT> <prog1> <prog2> <prog3>`
and asserts every verdict is OK. It FAILS (does not skip) when `SELFHOST_OUT` is unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part3.py

The self-hosted half costs seconds per program; the one ~15-minute build behind `SELFHOST_OUT` is
the integrator's, exactly as for `test_selfhost.py`.

## Notes

- Measure before changing anything, and measure the three shapes separately: a tuple literal, a
  tuple variable and a call-returned tuple take different type evidence in the same arm
  (`_tuple_slot_types` keyed by value for the first two, the callee annotation for the third), so
  one failing and the others passing names the evidence that was lost.
- Do not add a second slot reader beside `_tuple_elem_value`; if the fix needs a typed read, reuse
  it (its two branches are the authority on `MojoList *` vs boxed handle).
- A LIST literal (`*[1, 2]`) is part 2's arm; the slots check runs first only when
  `_tuple_slot_types` has an entry, so check which arm the failing shape actually took before
  editing either.

## Status (2026-12-10, light worker: reference measured, self-hosted half not run)

Landed: `test_gir_selfhost_worklist_part2_part3.py`, the named test. Its reference half
(`fire.py run` vs CPython, stdout and exit) passes on all three shapes; its self-hosted half
FAILS with `SELFHOST_OUT` unset, by design, so the doc is NOT deleted and the fix is not claimed.

Measured on the reference (`fire.py --dump-full`, shapes in the test's `SHAPES`):

- All three shapes run identically to CPython (`6`, exit 0).
- Tuple LITERAL `add3(*(1, 2), 3)` (module scope): builds a `MojoList *` with
  `mojo_mark_as_tuple`, then `mojo_list_get_int(_t1, 0/1)`. Evidence path: `_tuple_slot_types`.
- Call-returned tuple `add3(*pair(), 3)`: the reference declares `MojoList * pair(void)`, so the
  call result is a PLAIN LIST POINTER read with `mojo_list_get_int`, NOT the boxed int64_t handle
  `_tuple_elem_value`'s docstring describes. Evidence path: the callee's `-> tuple[...]`
  annotation. This is the reference's answer; the self-hosted binary's answer is unmeasured.
- Tuple VARIABLE spread at MODULE scope (`t = (1, 2, 3); print(add3(*t))`) does NOT take this arm:
  it goes through `_expand_sole_spread_into_fixed_slots` (`mojo_args_extend_word`, length-guarded
  `mojo_list_get_int` defaulting to 0). The test therefore puts the variable shape inside a
  function, where it takes this arm (`mojo_list_get_int(t, k)` x3).

Not established: which shape fails under the self-hosted binary (`object is not subscriptable`).
The reference path shows no defect in any of the three, so the failure is self-hosted-only.

Re-measured 2026-12-11 (light worker, reference half only): `test_gir_selfhost_worklist_part2_part3.py`
runs; the reference half passes, the self-hosted half FAILS with `SELFHOST_OUT is unset` (by design).
Line references in this doc have drifted: the arm is `mojo/backend_gimple/emit_calls.py:13273-13290`
(`_slots = gen._tuple_slot_types.get(_sv)`, fallback `_annotated_call_slots` at line 13281, element read
`gen._tuple_elem_value(_st, _sv, _i)` at line 13284), and `_annotated_call_slots` is at line 13163,
not 13052. Read the code as it is, not at the old numbers.

Next step (integrator, needs the binary):

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part3.py

after `python3 tools/selfhost_probe.py build <dir>`. If a shape is DIFFERENT, read its
`probe/<name>.ref` against the self-hosted `.ci` for the `mojo_list_get_int` / `_tuple_elem_value`
line. Note the probe compares `--dump-full` output and does not execute the program, so the
"exit 0 with CPython's output" half of Acceptance needs a run of the binary's own output, which
the probe does not do.

## PARKED (2026-12-13, respin worker a20cd-gir-selfhost-worklist)

Owner-directed park. This section is the complete cold-resume state.
Everything above is the pre-park doc, kept intact.

### Identity / where things live

- Claim: `a20cd-gir-selfhost-worklist` (registered by parent via
  `tools/control.py` for 24h; NOT released by this worker).
- Worktree: `work/a20cd-gir-selfhost-worklist`,
  branch `work/a20cd-gir-selfhost-worklist`, created at master HEAD
  `91ef64e26` ("Merge branch 'gir-perf2'").
- This doc was moved by the park commit from `bugs/hard/` to
  `bugs/xhard/` (same filename). Do not touch `bugs/hard/README.md`,
  `OPEN_WORK.md`, citations, `gates.json`, or the suite registry for
  this move — the landing stack regenerates those.

### Commits on this branch (in order)

1. `e2217f60c` — PARK checkpoint: two ported sibling fixes (below).
   This is the only source commit of this round. The `bugs/xhard/`
   move + this section is the following doc-only commit.
2. (doc-only park commit — hash is the commit that adds this section;
   read it from `git log` on the branch.)

No other commits were made on this branch. The named test
`test_gir_selfhost_worklist_part2_part3.py` already existed on master
(landed by the 2026-12-10/11 light workers) and is unchanged.

### What landed in e2217f60c (both are pre-existing master defects, not this bug's arm)

1. `fire.py` — async-runtime link hoisting, identical to the
   a20-gir-selfhost-worklist-part9-part2 sibling lane's diff:
   `build_executable`'s `fire_async_runtime.cpp` block moved out of
   `if cpp_code:` to after the `sibling_cpp_objs` loop, triggered by
   `'fire_async_runtime.h' in c_code or sibling_cpp_objs`, and now sets
   `cxx_link = True`. (Sibling defect (1) from the spawning brief —
   `jit_compile_and_execute`'s 7th parameter missing from
   `_SELFHOST_SIGS` — was ALREADY fixed on this HEAD by `fd911352f`:
   7 `int64_t` slots, verified against the `fire.py` definition
   (`input_file, src, opt_flag, debug_flag, program_args, auto_gpu,
   gcc_extra_flags`). No port needed; `test_selfhost_sigs.py` does not
   exist under that name — the sig pin is `test_selfhost_sig_types_declared.py`
   / the `_SELFHOST_SIGS` cases in `test_gimple.py`, not yet re-run for this.)
2. `runtime/fire_runtime.c` (+11 lines) — `mojo_dyn_cm_enter` /
   `mojo_dyn_cm_exit_normal` / `mojo_dyn_cm_exit_exc` special-case
   registered open-file words (`mojo_is_registered_file(w)`: enter
   returns `w`, exits call `mojo_close`). Identical hunks to sibling
   commit `a6ab8d09e` ("Self-host: recover from upstream churn (…,
   with-open handles)", NOT an ancestor of this branch's HEAD;
   landing dedupes). The `mojo_box_none_if_null` part of that sibling
   commit was deliberately NOT ported (different defect, other lane).

### Measured this round (reference path — all verified by running, 2026-12-13)

- CPython on the test's three shapes: all print `6`, exit 0.
- Reference half of the named test PASSES in this tree:
  `test_reference_matches_cpython_on_each_shape ... ok` (run under
  `tools/memslot.py --gb 8`).
- Reference `--dump-full` C for the three shapes (scratch `.tmp/refprobe/`):
  all three take THIS arm (not the literal/star fallbacks) and read
  slots with plain `mojo_list_get_int` on a `MojoList *`:
  literal — list built + `mojo_mark_as_tuple` + `mojo_list_get_int(_t1, 0/1)`;
  function-local variable — `mojo_list_get_int(t, 0/1/2)`;
  call-returned — `pair()` declared `MojoList * pair(void)`, result read
  with `mojo_list_get_int(_t1, 0/1)`. So on the reference the call shape
  is a PLAIN LIST POINTER read, NOT the boxed `int64_t` handle
  `_tuple_elem_value`'s docstring describes (consistent with the
  2026-12-10 status above).
- Generated C for the compiler's own arm functions (reference-compiled
  single modules into `.tmp/emit_calls.ci`, `.tmp/loops_shared.ci`,
  `.tmp/emit_exprs.ci`, `.tmp/module_gen.ci` — scratch, gitignored):
  the arm's `.get` misses are boxed-getter misses
  (`mojo_dict_get_boxed` / `mojo_dict_get_boxed_kw`) whose None box
  unwraps via `mojo_box_word` to word 0, so the `is None` checks
  (`_slots == box_word(box_none())`, i.e. `== 0`) and the
  short-circuited `len()` (`mojo_len_word`, only reached when
  `_slots != 0`) are miss-safe in the compiled form — same at
  `_tuple_elem_value`'s two `_pst` reads (loops_shared.py:80-84 and
  :156-158, guarded `mojo_word_subscript`). No smoking gun was found
  statically in the arm; the remaining hypotheses are evidence-side
  (slot record keyed differently under the binary → fallback arm →
  DIFFERENT-but-runnable, or `_get_actual_type` branch difference for
  the call shape). The binary probe, once it can run, is the arbiter.

### Self-hosted binary state (three build attempts, fleet memslot contention throughout)

Out dir used throughout:
`a20cd-selfhost`
(logs `a20cd-selfhost-build{,2,3}.log` beside it).

1. Build 1 (master HEAD + nothing): memcap-killed at its 60-min wall
   limit under contention (peak 15 GB) before finishing. No binary.
2. Build 2 (`--minutes 240`, HEAD + fire.py async fix already in tree —
   the edit landed while the job was still queued): SUCCEEDED
   (peak 13.2 GB). Named test with `SELFHOST_OUT` then FAILED all three
   shapes `rc=1 DIFFERENT`: the binary cannot read ANY input file —
   `Error reading <file>: object does not support the context manager
   protocol`, from `with open(input_file)` at fire.py:2030 main(),
   compiled to `mojo_dyn_cm_enter` on an untyped file word, and no
   file `__enter__` exists in the runtime class table (regression
   from contextlib part15, commit `7342f4a79`). Confirmed universal:
   `mojo_selfhost --dump-full` on a trivial `print(1)` program fails
   identically. This blocked the per-shape probe entirely — it is
   NOT evidence about the tuple-slot arm.
3. The runtime with-open port (e2217f60c item 2 above) was verified on
   the REFERENCE compiled path before rebuilding:
   `tools/pydiff.py` on an absolute-path `with open(...)` probe script
   (`.tmp/withopen2.mojo`, prints `87` under CPython) → `OK 1`.
   (An earlier relative-path probe PYFAILed on path resolution in
   pydiff's temp cwd, not on the fix.)
4. Build 3 (`--minutes 240`, HEAD + e2217f60c): admitted after a long
   memslot queue and STILL RUNNING at park time (generation done;
   `gcc-mp-15 … cc1` compiling the big `fire.ci` TU at ~100% CPU;
   memslot holder pid 55289 / build pid 50013 as of the park check).
   It writes `mojo_selfhost` into the out dir only on success
   (`shutil.copy` at the end), so the 08:35 binary still in that dir
   is the OLD build-2 binary — do not mistake it for build 3.
   A harness "process daemon stopped" report during build 3 was
   spurious for the job itself: the memslot/memcap/build process
   tree survived and kept running (verified by `ps`). On resume,
   first check `a20cd-selfhost-build3.log` and the binary's mtime;
   if the processes are gone and no new binary landed, resubmit:
   `python3 tools/memslot.py --gb 30 --minutes 240 --label a20cd-gir-selfhost-worklist -- python3 tools/selfhost_probe.py build <out>`
   (CAS is warm from builds 1–3; expect generation to hit cache and
   the gcc TU compile to dominate).

### Exact remaining items (in order)

1. Get a completed build-3 (or fresh) binary per above; smoke it:
   `mojo_selfhost --dump-full` on a trivial program must exit 0 and
   write a `.ci` (proves the with-open fix end-to-end in the binary).
2. Run the named test:
   `SELFHOST_OUT=<out> python3 test_gir_selfhost_worklist_part2_part3.py`
   (under `tools/memslot.py --gb 8`). Reference half already passes.
   Record per shape: identical, or DIFFERENT + read
   `<out>/probe/<name>.ref` vs the self-hosted `.ci` around the
   `mojo_list_get_int` / `_tuple_elem_value` lines, per the "Next
   step" above. Also record for the call shape whether the binary
   reads the result as plain `MojoList *` (reference answer) or as
   the boxed handle — Acceptance requires this measured, not inferred.
3. Probe `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py`
   (the whole file needs parts 1/2/4 arms too; this part owns only
   its `add3(*(1, 2), 3)` line). Note parts 1/2/4 have their own
   lanes/docs; do not touch their arms.
4. If a shape is DIFFERENT: fix in the tuple-slot arm only
   (`mojo/backend_gimple/emit_calls.py` `lower_call_arg_pairs`,
   currently ~14321-14329; `_annotated_call_slots` ~14195) reusing
   `_tuple_elem_value` (`mojo/middle/loops_shared.py:41`) — do not add
   a second slot reader. Then rebuild (CAS-warm) and re-probe.
   If all three shapes are identical and funcs/28's tuple line is
   OK: full-fix outcome — DELETE this doc in the same commit as the
   (no-op or fix) landing, run
   `python3 tools/dangling_doc_refs.py --ratchet` until clean, and
   rewrite the citations that name this doc's path (test_suite.py
   ~5679 comment naming this doc's former xhard path;
   sibling docs part2-part1/part2-part2/part2-part4 headers;
   bugs/hard/README.md row is landing-stack territory — the park
   directive forbade touching it at park time, re-check at deletion).
5. Verification owed for any code change (none beyond e2217f60c yet):
   the named test (above) + targeted tests for touched paths +
   `python3 tools/suite.py stdlib` if fire_compiler/gimple_codegen/
   module_loader/mojo backend_gimple/mojo middle are touched
   (e2217f60c touches fire.py + runtime only, but run stdlib once if
   the tuple-arm fix lands). Also run `test_selfhost_sig_types_declared.py`
   once to pin defect (1) on this HEAD. Do NOT run gate/bootstrap/
   native/full check (owner's call).
6. Deletion bar (Acceptance, unchanged): three shapes OK under the
   binary (probe identical, exit 0) with the call shape's
   boxed-vs-list reading recorded from the binary, funcs/28 OK once
   sibling parts cover their arms, and reference behaviour unchanged
   (already verified). Until then this doc stays (now in xhard/).

### Blockers / caveats

- Fleet memslot queue is the critical path: sibling GIR lanes run
  30 GB self-host builds back-to-back (40–70 min each under
  contention); builds 1–3 this round spent hours queued/running.
  Budget `--minutes 240` minimum for any rebuild.
- Unverified caveats: no shape's self-host verdict exists yet (the
  only binary probe run died at file-read before codegen); the
  static compiled-C analysis above is evidence about miss-safety of
  the `.get` patterns, not a substitute for the probe; build 3's
  outcome at park time is unknown (may since have completed into
  the out dir — check mtime/log first on resume).
- Scratch (gitignored, may or may not survive): `.tmp/refprobe/`
  (three shape programs + reference .ci), `.tmp/emit_calls.ci`,
  `.tmp/loops_shared.ci`, `.tmp/emit_exprs.ci`, `.tmp/module_gen.ci`,
  `.tmp/withopen{,2}.mojo`, root `withopen.ci`. Nothing in `.tmp/`
  is committed or needed for resume beyond regenerating dumps.
- Left uncommitted at park time: nothing except gitignored scratch
  (`.tmp/*`, `withopen.ci`, `__pycache__`). `git status` was clean
  apart from the two checkpoint files and this doc move.

## Status (2026-12-13, xhard-resume lane a20n85-gir-selfhost-worklist-part2-pa: planning-grade, build admission blocked)

Branch `work/a20n85-gir-selfhost-worklist-part2-pa`. Unpark move alone:
`b1d465fd2` (this doc `bugs/xhard/` -> `bugs/hard/`), on base master
`20af0ee8a`. No code change this round, so no stdlib suite run is owed;
the doc is NOT deleted: the Done-when self-hosted half is unobserved
(see below), and a failure with `SELFHOST_OUT` unset is by design, not
a probe verdict.

### Verified this round (by running; reference path only)

- Named test reference half passes:
  `test_reference_matches_cpython_on_each_shape ... ok` (1.336 s).
  The full named test then fails only on
  `test_selfhosted_codegen_matches_reference_on_each_shape` with
  `SELFHOST_OUT is unset` (exit 1, by design).
- `test_selfhost_sig_types_declared.py`: `PASS (3 struct types declared)`,
  exit 0. This pins the PARKED defect (1) on this HEAD.
- Both PARKED checkpoint ports are ancestors of this HEAD
  (`e2217f60c` and `a6ab8d09e`): the `fire.py` async-runtime hoist is
  at `fire.py:1530` (`'fire_async_runtime.h' in c_code or
  sibling_cpp_objs`, `cxx_link = True`), and the registered-file
  dyn-cm special cases are at `runtime/fire_runtime.c:29305`
  (enter returns the word), `:29323` and `:29345` (exits close it).
  The build-2 universal with-open blocker in PARKED is therefore
  addressed in-tree; re-verified on the reference compiled path:
  `tools/pydiff.py` on an absolute-path `with open(...)` probe that
  prints `87` under CPython reports `OK 1`. The binary end-to-end
  smoke (integrator step 3 below) is still unobserved.
- Reference dumps re-measured (scratch `.tmp/refprobe85/`, gitignored):
  all three shapes print `6`, exit 0 under both CPython and
  `fire.py run`; `fire.py --dump-full` shows literal =
  `mojo_mark_as_tuple` + `mojo_list_get_int(_t1, 0/1)`, in-function
  variable = `mojo_list_get_int(t, 0/1/2)`, and call-returned =
  `MojoList * pair(void)` with `mojo_list_get_int(_t1, 0/1)` — a plain
  list-pointer read in the reference, not the boxed `int64_t` handle.
  `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py` also
  matched CPython under `fire.py run` (reference only).
- Current arm location on this HEAD (supersedes PARKED line refs):
  `mojo/backend_gimple/emit_calls.py:15129-15137` in
  `lower_call_arg_pairs` (`_tuple_slot_types.get`, fallback
  `_annotated_call_slots`, then `gen._tuple_elem_value`);
  `_annotated_call_slots` at `emit_calls.py:14998-15006`;
  `_tuple_elem_value` at `mojo/middle/loops_shared.py:41`.

### Build admission (measured queue; no probe verdict exists)

- A gb30 `--minutes 240` build from THIS tree was enqueued under
  `tools/memslot.py` (label `a20n85-gir-part2p3-build`, ticket 2977,
  absolute out dir under the session temp dir). `memslot status`
  showed 6 ahead in strict FIFO — ticket 2506 (gb30, waited
  ~14664 s), three gb24 tickets of a gate-suite run, and the queued
  gb30 sibling builds — with system used 105.2–117.0 GB against the
  120 GB cap and 0 GB of the 96 GB budget reserved, so the head gb30
  job (which needs system used at or below ~90 GB) could not admit.
- The queued wrapper was killed by exact pid after `ps`
  identification (memslot pid first, then its shell wrapper); its
  ticket is gone and the build log ends `BUILD_EXIT:143` while still
  queued. No binary was produced this round, and NO self-hosted
  verdict — identical or DIFFERENT, for any shape — is claimed.
  Sibling queued builds are not proof for this tree and were not used.
- A gb8 memslot attempt for the reference test queued the same way
  (7 ahead, system used 115.5 GB); that wrapper was likewise killed
  by exact pid and its ticket removed, after which the light
  reference test above was run directly.

### Exact integrator steps (next round, in order)

1. Check `python3 tools/memslot.py status` until the FIFO head clears
   (system used at or below ~90 GB and the gb30 tickets ahead gone).
   Do not jump the queue or raise the cap.
2. Build from this tree:
   `python3 tools/memslot.py --gb 30 --minutes 240 --label a20n85-gir-part2p3-build -- python3 tools/selfhost_probe.py build <absolute out_dir>`
   (CAS should be warm; PARKED builds 1–3 spent most of their time
   queued/running the gcc TU, so keep the 240-minute budget).
3. Smoke the binary: `<out_dir>/mojo_selfhost --dump-full` on a
   trivial `print(1)` program must exit 0 and write a `.ci`
   (the PARKED build-2 universal with-open failure, end-to-end).
4. Run the named test:
   `SELFHOST_OUT=<out_dir> python3 test_gir_selfhost_worklist_part2_part3.py`
   Record per shape identical/DIFFERENT; on DIFFERENT, diff
   `<out_dir>/probe/<name>.ref` against the self-hosted `.ci` around
   the `mojo_list_get_int` / `_tuple_elem_value` lines, and record
   for the call shape whether the binary reads a plain `MojoList *`
   (the reference answer measured above) or the boxed handle —
   Acceptance requires this from the binary, not inferred.
5. Probe `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py`
   the same way; this part owns only its `add3(*(1, 2), 3)` line.
6. If a shape is DIFFERENT: fix only in the tuple-slot arm
   (`emit_calls.py:15129-15137` / `_annotated_call_slots` at 14998)
   reusing `_tuple_elem_value` (`loops_shared.py:41`) — no second
   slot reader. Then rebuild (step 2, CAS-warm) and re-probe
   (steps 4–5). Remaining hypotheses are the PARKED ones: slot
   evidence keyed differently under the binary (fallback arm,
   DIFFERENT-but-runnable), or an `_get_actual_type` branch
   difference for the call shape.
7. Verification owed for any code change from step 6: the named
   test (step 4) + targeted tests for the touched path +
   `python3 tools/suite.py stdlib` exit 0 (compiled-path touch;
   `MEMLIMIT_GB=8` rerun is acceptable per lane instructions).
   No gate/bootstrap/native/full check by the lane.
8. Deletion bar: all three shapes identical under a binary built
   from this tree (step 4), call-shape reading recorded from the
   binary, funcs/28 tuple line OK (step 5, sibling arms aside), and
   reference behaviour unchanged (already verified above). Only
   then delete this doc in the same commit, run
   `python3 tools/dangling_doc_refs.py --ratchet` to zero NEW, and
   rewrite citations naming this doc's path (re-check at deletion).
