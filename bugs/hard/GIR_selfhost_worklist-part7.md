SPLIT: GIR_selfhost_worklist-part7-part1, GIR_selfhost_worklist-part7-part2, GIR_selfhost_worklist-part7-part3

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
