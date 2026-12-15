SPLIT: GIR_selfhost_worklist-part7-part1, GIR_selfhost_worklist-part7-part3

# GIR self-host worklist part 7: keyword-argument packing for bare-statement calls

Split from `GIR_selfhost_worklist` (hard). A call used as a bare statement (value discarded) with
keyword arguments is packed wrongly in the compiled path. The minimal repro already exists in the
repo: `test_kwargs_stmt.py` (`my_func(x, b=20)` as an ExprStmt).

Affected corpus program: `funcs/26_kwargs_sorted_items.py`.

## Goal

Make the compiled path pack keyword arguments for a statement-level call the same way it does for
an expression-level call, so `my_func(x, b=20)` as a statement passes `b=20` as the second argument.

## Acceptance

- `funcs/26_kwargs_sorted_items.py` is OK under the self-hosted binary.
- `test_kwargs_stmt.py` still passes on the interpreter.
- The doc records the function in the statement-lowering path that drops the keyword packing,
  and whether the expression-level path already has the correct packing to reuse.

## Done when

New test `test_gir_selfhost_worklist_part7.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/funcs/26_kwargs_sorted_items.py`
and asserts the line for funcs/26 reads `identical` (the probe prints `identical`/`DIFFERENT`,
not `OK`). It fails when `SELFHOST_OUT` is unset.

## Notes

- Part 2 of this worklist is a different site (`lower_call_args`, the one-pair path). Do not merge
  the two fixes; if both touch `lower_call_args`, keep this one on the statement path.
- The measured defect class is "keyword arguments on an ExprStmt call"; check the expression-level
  path first so the fix reuses its packing.

## Status (2026-12-10)

**Partial fix landed; the doc stays open until the self-host probe runs.**

- Root cause: `_gen_stmt_ExprStmt` (`mojo/backend_gimple/emit_stmts.py`) built `kwarg_dict`
  and `_kwarg_exprs` with the raw keyword names. The value-receiving path
  (`_lower_named_call`, `emit_calls.py`, the `kwarg_dict` build) routes the same names through
  `_ggc_as_str`, the same-module `str` view. The imported `fire_compiler._as_str` is not one a
  call site resolves in this file, so in the self-hosted compiled path a name stayed an erased
  word, `'b' in kwarg_dict` missed in the padding loop, and `b` took its default (10) instead of 20.
- Expression-level path: it already packs correctly (`_lnc_pad_args` / `_pack_kwargs_slot_call`
  in `emit_calls.py`), and the statement path calls the same `_pack_kwargs_slot_call`. The fix
  is therefore only the key normalisation, reusing `ggc._ggc_as_str`.
- Landed: `emit_stmts.py` `_gen_stmt_ExprStmt` normalises both keyword maps with `ggc._ggc_as_str`.
  The Python reference output is byte-identical before and after for `test_kwargs_stmt.py`,
  `tools/pydiff_corpus/funcs/26_kwargs_sorted_items.py` and a statement-vs-expression variant
  (the reference keys are already `str`, so this is expected).
- Landed: `test_gir_selfhost_worklist_part7.py`, which runs `tools/selfhost_probe.py probe` on
  funcs/26 against `SELFHOST_OUT` and fails when it is unset.
- `test_kwargs_stmt.py` still passes on the interpreter (`fire.py run`, exit 0).

**Still missing (next step):**

1. Build the self-host binary (`python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>`)
   and run `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py`. It must print
   `identical` for funcs/26. Before the fix this is the failing case; confirm it fails on master.
2. When that passes, `git rm` this doc and run `python3 tools/dangling_doc_refs.py --ratchet`.
3. The probe prints `identical`/`DIFFERENT`, not `OK` as the doc's acceptance says; the test
   asserts `identical`.
4. `_gen_print(node.value.args, node.value.kwargs)` in the same function still reads raw keyword
   names. It was not changed here; check it when the probe result comes back.

### 2026-12-10 round (part7-2)

- The partial fix (254d330b8) is already an ancestor of this branch's HEAD (on master); no
  code change was needed this round.
- Light checks run: `python3 fire.py run test_kwargs_stmt.py` exits 0 (interpreter). With
  `SELFHOST_OUT` unset, `test_gir_selfhost_worklist_part7.py` fails with the intended message.
- Still open, and it needs a heavy run this worker may not do: step 1 above (build the
  self-host binary, run the probe, expect `identical` for funcs/26). Until then the defect is
  not confirmed fixed on the self-hosted binary.
- Item 4 (`_gen_print` in `emit_infra.py`, `kw_name == 'file' / 'end' / 'sep'` on raw names)
  is unchanged. It may hit the same erased-word problem, but it is unverified; check it with
  the probe result, not before.

### 2026-12-10 round (part7-3): planning note for item 4 (no code change)

Read-only check; no heavy run (self-host build is the integrator's).

- `_gen_stmt_ExprStmt` returns early for `print` at `emit_stmts.py` (the
  `raw_name == 'print'` branch, `gen._gen_print(node.value.args, node.value.kwargs)`)
  BEFORE the `ggc._ggc_as_str` normalisation of `kwarg_dict`/`_kwarg_exprs` (~line 7412).
  So the landed fix does NOT cover a statement-level `print(..., file=..., end=..., sep=...)`.
- `_gen_print` (`emit_infra.py` ~12934) compares raw names: `kw_name == 'file'`,
  `'end'`, `'sep'`. In the self-hosted path these can be erased words, in which case
  `file=sys.stderr` silently goes to stdout and `end=`/`sep=` are dropped (same class as
  the kwargs bug, but for print).
- Planned fix if the probe confirms it (or a targeted print-kwargs repro shows it):
  normalise `kw_name` in `_gen_print` with the same-module `str` view. `emit_infra.py`
  cannot import `emit_calls._ggc_as_str` without checking for an import cycle, so either
  add a same-module `-> str` helper in `emit_infra.py` or verify the `ggc` alias resolves
  there first. Test: a `print("x", file=sys.stderr)` / `print("a", "b", sep="")` statement
  in a struct method, compiled and compared against the reference.
- Next step is unchanged: run the probe (step 1 above). Only then decide between this
  item-4 fix and closing the doc.

### 2026-12-10 round (part7-4): item 4 landed (print kwarg names)

- `emit_infra.py` `_gen_print`: each keyword name is now normalised with `ggc._ggc_as_str`
  (`ggc` is already a module-level import of `emit_calls` in `emit_infra.py`, so no new
  cycle) before the `'file'` / `'end'` / `'sep'` comparisons. Same reasoning as the landed
  `_gen_stmt_ExprStmt` fix. The reference path's names are `str`, so the change is the identity there.
- Not covered by a fail-before quick test: the only observable of the erased-word miss is the
  self-hosted binary, and the Python reference cannot reproduce it. The defining check is still
  the probe in step 1 above, which should now also cover a statement-level
  `print("x", file=sys.stderr)` / `print("a", "b", sep="")` in a struct method (add a corpus
  case for it when the probe is run).
- Light checks run: `import mojo.backend_gimple.emit_infra` succeeds; `python3 fire.py run
  test_kwargs_stmt.py` exits 0; `test_gir_selfhost_worklist_part7.py` with `SELFHOST_OUT`
  unset fails with the intended message.
- Still open: step 1 (self-host build + probe, expect `identical` for funcs/26 and the print
  case). The doc stays open until that runs.

### 2026-12-11 round (part7-5): read-only check of the landed code; still needs the heavy probe

No code change; the self-host build and probe are the integrator's to run (a light worker may not build `mojo_selfhost`).

- Item 4 is closed by reading: `_gen_print` (`emit_infra.py` ~13295) normalises each keyword name with
  `ggc._ggc_as_str` before the `'file'`/`'end'`/`'sep'` comparisons, so the early `print` return in
  `_gen_stmt_ExprStmt` (which runs before the kwarg-map normalisation) no longer leaves raw names.
- Probe-output parsing checked against `tools/selfhost_probe.py` `probe()`: each line starts with the
  name padded to 28 columns followed by a space, and carries `identical` or `DIFFERENT`. The test's
  `startswith(name + ' ')` / `'identical' in lines[-1]` match that format.
- Light checks: `env -u SELFHOST_OUT python3 test_gir_selfhost_worklist_part7.py` exits 1 with the
  "SELFHOST_OUT is unset" message; `python3 fire.py run test_kwargs_stmt.py` exits 0.
- Still open: step 1 above (build `mojo_selfhost`, run the probe and the test with `SELFHOST_OUT`, expect
  `identical` for funcs/26). The doc stays open until that runs. The fail-before confirmation on master
  also still needs that build.

### 2026-12-13 round (a20n21): bare-statement `f(**extra)` misbound in the reference path — fixed, probe still open

Landed on branch `work/a20n21-gir-selfhost-worklist-part7`, commit a17a11b0d. Partial fix; the doc stays.

- New measured defect, in the reference compiled path (not only the self-hosted one):
  `tools/pydiff.py` on `funcs/26_kwargs_sorted_items.py` was WRONG at output line 15
  (compiled `0`, CPython `2`, from `describe(**extra)`), although the interpreter matched
  CPython and the minimal expression-level `keys_of(**extra)` compiled correctly.
- Root cause: `_expand_sole_spread_into_fixed_slots` (`mojo/backend_gimple/emit_calls.py`).
  `_bind_star_callee_spread` declines a `**kwargs`-only callee (no `*args` slot), and the
  expansion fallback then looked the keywords parameter's NAME up inside the forwarded dict
  (`mojo_dict_contains(extra, "kwargs")` in the generated C), missed, and filled the
  `MojoDict *` slot with NULL. The expression path never took this route
  (`_pack_kwargs_dict` copies the dict), which is why only the statement shape failed.
- Fix: the expansion marks the callee's `**` C slot (`_kw_slot_pos`, from
  `_root_function_def` params — `_callee_slot_layout` strips the `**`) and fills that slot
  with `mojo_dict_copy` of the forwarded dict instead of the by-name lookup. Hint-named
  method callees (no root definition) keep the previous lookup.
- Pin: `test_gir_selfhost_worklist_part7_stmt_dstar.py` (structural guard + pydiff on
  funcs/26; fail-before is the measured WRONG above), registered in `test_suite.py`'s
  UNREGISTERED table like the sibling part7 pins.
- Measured after the fix: pydiff `funcs/26` OK (was WRONG); neighbours funcs/25, 27, 28, 29,
  41, 42 and params/07, 20, 30, 31 all OK (`8 programs: OK 8` and the 26+41+42 batch);
  `test_gir_selfhost_worklist_part7_stmt_dstar.py` and `..._part1.py` PASS;
  `fire.py run test_kwargs_stmt.py` exit 0. `python3 tools/suite.py stdlib`: RESOURCE-capped
  at the 4 GB tiny ceiling under load, then PASS with `MEMLIMIT_GB=8`
  (1 passed, `stdlib-dylib` disabled by its own pre-existing doc switch).
  Tiny pydiff runs were memcap-capped at 8 GB after a memslot queue wait stalled behind
  24–30 GB self-host builds (measured peaks 0.2–1.5 GB).

**Still missing (unchanged next step):**

1. The self-host probe, with a binary built from THIS tree: `python3 tools/memcap.py
   --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>`, then
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py` must print `identical`
   for funcs/26 and funcs/41. Not run here: a copied sibling binary (built clean at
   40f5fc509 in its own lane's tree) produced corrupt `.ci` (`BAD-UTF8`, plus a
   `KeyError: 'full'` crash on funcs/26) in both trees, so it is broken independently and
   is evidence neither way; the fresh sibling builds in flight come from trees without
   commit a17a11b0d, so they cannot verify this fix either.
2. On a green probe, `git rm` this doc and run `python3 tools/dangling_doc_refs.py --ratchet`.
3. Untouched, separate docs: the padding loop's default-name `_as_str` sites
   (part7-part1-part2) and the part3 bookkeeping deletion of the three hard docs.

### 2026-12-14 round (a20n309): reference half fresh green; probe still blocked by the self-host regression — no build attempted

Branch `work/a20n309-gir-selfhost-worklist-part7`, base `66623db7a`.
Partial round; the doc stays open. No code change: the reference half
needs none, and the self-host half is blocked outside this lane.

- Regression check first (per lane scope, before any build decision):
  the a20n304 bisect lane's latest status is `3e199e994` on its own
  branch (not on master): its scan fix `b4c7e0669` landed there with
  the per-module `full_arg_pairs` refusal gone and pin/neighbours/
  stdlib-syntax green, but the fleet-form gb30 confirmation is still
  pending. Master tip `66623db7a` (a20n299 landed) still records the
  build red at the `emit_calls` `full_arg_pairs` refusal. The earlier
  green baseline `879acb224` rests on fix `0df15425b` (already an
  ancestor here). Since the regression lane does not report the
  build green again, no gb30 build was attempted this round.
- Reference half, fresh (gb8 `tools/memslot.py` wrappers):
  `tools/pydiff.py` on funcs/26 + funcs/41: `2 programs: OK 2`;
  neighbours funcs/25, 27, 28, 29, 41, 42, 43 + params/07: OK 8;
  params/20, 30, 31 (correct corpus names): `3 programs: OK 3`.
  Pins: `test_gir_selfhost_worklist_part7_stmt_dstar.py` PASS,
  `..._part1.py` PASS, `..._part2_part1.py` PASS;
  `..._part1_part2.py` and `..._part2.py` pass their reference halves
  and then fail only at the probe half with the intended
  `SELFHOST_OUT is unset` message (exit 1). `python3 fire.py run
  test_kwargs_stmt.py` exits 0. The named test
  `test_gir_selfhost_worklist_part7.py` with `SELFHOST_OUT` unset
  fails with the intended message (exit 1).
- No reference fix owed: the statement-kwarg normalisation
  (`254d330b8`), the item-4 `_gen_print` normalisation, and the
  statement `f(**extra)` expansion fix (`a17a11b0d`) are all
  ancestors of this base, and the reference already matches CPython
  on every case above. No compiled-path file was touched this round,
  so no stdlib-syntax run was owed.

**Still missing (unchanged next step):**

1. After the a20n304 scan fix lands on master and its fleet gb30
   confirmation reports green: one from-tree build
   (`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py
   build <dir>`, no nested memcap), then
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py`
   must print `identical` for funcs/26 and funcs/41. Sibling/CAS
   binaries are never proof.
2. On a green probe, `git rm` this doc in the same commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` (zero NEW).

### 2026-12-14 round (a20n356): reference half fresh green at b37b04454; no gb30 (fleet green still unreported)

Branch `work/a20n356-gir-selfhost-worklist-part7`, base `b37b04454`
(master tip at start of round). Partial round; the doc stays open.
No code change: no compiled-path file was touched, so no
stdlib-syntax run was owed.

- Regression check first: the a20n304 scan fix `b4c7e0669` landed
  on master in `237042a19` and is an ancestor of this base (as is
  the `879acb224` green baseline). The regression status at this
  base still records the fleet gb30 confirmation for that fix as
  pending, with no green report on master. The confirmation
  lane's branch `work/a20n320-codegen-selfhost-build-regressed`
  still tips at `237042a19` (no confirming commit readable), so
  no gb30 build was run this round and no sibling build was
  duplicated. The latest fleet-form build reported by a sibling
  lane is a20n302 (branch
  `work/a20n302-gir-selfhost-worklist-part7-pa`, commit
  `c67992374`, base `e9a59a015`, pre-dating `237042a19`): exit 1,
  `build failed`, peak 19.4 GB, 124 distinct gcc `: error:` sites,
  no `mojo_selfhost` produced. First diagnostics verbatim:
  `mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]`;
  `mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__bare_name_target_names_9f63a2'? [-Wimplicit-function-declaration]`.
  That build's generation-first refusal was the
  `full_arg_pairs` refusal in `emit_calls` (fixed at its scan by
  `b4c7e0669`); a post-`237042a19` lane (a20n347, commit
  `78c2cf75e`, base `167ee76d1`) reported the per-module
  `emit_calls` dump clean with that locus gone (peak 0.7 GB) and
  likewise ran no gb30 pending a20n320. Whether the downstream
  implicit-declaration family above survives `b4c7e0669` is
  therefore still unconfirmed on master.
- Reference half, fresh (gb8 `tools/memslot.py` wrappers for the
  pydiff/pin runs): `tools/pydiff.py` on funcs/26 + funcs/41:
  `2 programs: OK 2`, exit 0, peak 0.4 GB.
  `test_gir_selfhost_worklist_part7_stmt_dstar.py` PASS (2 PASS
  lines); `test_gir_selfhost_worklist_part7_part1.py` PASS (2 PASS
  lines); `python3 fire.py run test_kwargs_stmt.py` exits 0.
  The named test `test_gir_selfhost_worklist_part7.py` with
  `SELFHOST_OUT` unset fails only with the intended
  `SELFHOST_OUT is unset` message, exit 1.
- No reference fix owed: the statement-kwarg normalisation
  (`254d330b8`), the item-4 `_gen_print` normalisation, and the
  statement `f(**extra)` expansion fix (`a17a11b0d`) are all
  ancestors of this base, and the reference already matches
  CPython on every case above.

**Still missing (unchanged next step):**

1. After the a20n320 confirmation reports the fleet gb30 build
   green on master: one from-tree build
   (`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py
   build <dir>`, no nested memcap), then
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py`
   must print `identical` for funcs/26 and funcs/41. Sibling/CAS
   binaries are never proof.
2. On a green probe, `git rm` this doc in the same commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` (zero NEW).

### 2026-12-14 round (a20n400): part 7 part 2 closed — funcs/42 probe `identical`

- The part 7 part 2 doc (the statement-level `print(..., file=sys.stderr)`
  arm of `_gen_print`, fix `2fc78b771`) is deleted in this commit. A
  from-tree gb30/240 `tools/selfhost_probe.py build` succeeded (peak
  17.9 GB, exit 0; fleet green `3169f082c` is an ancestor of this base)
  and `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part2.py`
  under an 8 GB memslot printed `42_print_file_stderr ... identical`
  (structural half PASS, exit 0). Fresh reference half:
  `tools/pydiff.py` on funcs/42 printed `1 programs: OK 1`, and the
  reference `.ci` (1,599 lines) emits `mojo_print_stderr` x6 for the two
  `file=sys.stderr` statements and `mojo_print` x14 for the stdout and
  sep/end ones, so a missed `'file'` comparison is a `DIFFERENT` verdict,
  not a silent pass.
- The SPLIT line above is repaired (part 7 part 2 removed: keyword-name
  erasure on the self-hosted compiled path is the closed defect), the
  hard-index row is removed, and the part-3 closing doc's citation is
  rewritten in the same commit. This parent doc stays open for its own
  funcs/26 + funcs/41 probe.
