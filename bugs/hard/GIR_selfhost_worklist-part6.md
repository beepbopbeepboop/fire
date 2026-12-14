SPLIT: GIR_selfhost_worklist-part6-part1, GIR_selfhost_worklist-part6-part2 (both halves landed: part 1 annotated gen on _lower_StringLiteral; part 2 re-tags _spec/_conv with _as_str; this parent awaits the integrator self-host probe, then final verify and delete)

# GIR self-host worklist part 6: `!a` conversion dropped on a literal f-string

Split from `GIR_selfhost_worklist` (hard). In a literal f-string, the `!a` conversion is dropped
in the compiled path, so the value is formatted with `str` where CPython uses `ascii()`.

Affected corpus program: `strings/10_fstring_conversions.py`.

## Goal

Make the compiled f-string lowering honour the `!r`, `!s` and `!a` conversions on a literal f-string
(as it already does on a non-literal one, if it does; measure that first).

## Acceptance

- `strings/10_fstring_conversions.py` is OK under the self-hosted binary.
- `f"{x!a}"` for a non-ASCII string prints the `ascii()` escaping, matching CPython.
- The doc states whether the non-literal f-string path already handles `!a`; if it does, the fix
  reuses that path and does not add a parallel one.

## Done when

New test `test_gir_selfhost_worklist_part6.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/strings/10_fstring_conversions.py`
and asserts verdict OK. It fails when `SELFHOST_OUT` is unset.

## Notes

- Find where the f-string parser stores the conversion character and where the literal-chunk
  path reads it. The drop is at the handoff between them.

## Status (2026-12-10): planning round — measurement and plan, no fix landed

### Measured

- **The reference (python-hosted) compiled path is already correct.** `python3 fire.py --dump-full
  10_fstring_conversions.py` (copy in a scratch dir) lowers every `!a` interpolation through
  `mojo_repr_str_or_none(...)` then `mojo_ascii_escape(...)`, e.g. `text!a` at the `print` near
  line 1213 of the `.ci`, and `'é'!a` near line 1231. `python3 fire.py run` prints `'\xe9'` for that
  line, matching CPython. So the defect exists only in the SELF-HOSTED binary (`mojo_selfhost`), which
  is what `CODEGEN`'s corpus runs.
- **The non-literal path also handles `!a`.** `mojo/backend_gimple/cpp_core.py::_cpp_string_literal_expr`
  and `emit_exprs.py::_lower_StringLiteral` both have a `!a` arm that calls `mojo_ascii_escape`
  (runtime: `runtime/fire_runtime.c`, `mojo_ascii_escape`). The conversion is parsed by one
  function, `mojo/middle/resolve_shared.py::_parse_fstring_parts`, for every consumer, so there is
  no separate parser to reuse or duplicate. The fix must stay in the shared consumers.
- **Likely mechanism (unconfirmed).** `emit_exprs.py` (~line 563) reads the parser's tuples with
  `for kind, text, _spec, _conv in parts:`. `resolve_shared.py` (~lines 2277-2300) documents that
  a tuple-unpack from an UNKNOWN iterable types each slot `int64_t` (the "storage default"). Under
  the self-hosted build the `_conv` slot is therefore a boxed word, so `_conv == 'a'` (and
  `== 'r'`) compares an address, the arm is skipped, and the value falls to `_stringify_value`
  (plain `str`). The existing workaround in the same loop, `_as_str(_pv2)` on the lit path, shows
  the established fix shape: `fire_compiler._as_str` (~line 5292) re-tags a boxed slot as `str`.
  Note the same untyped slots `_spec` (`if _spec and not _conv`) and `_pc` are read the same way.

### Decision needed

- Confirm the mechanism on the self-hosted binary before choosing the fix. Two candidates, both
  applied at the one consumer: (a) re-tag each slot read in the main `for` loop with `_as_str`
  (the `_pv2` pattern) and compare `_conv`/`_spec` as re-tagged strings; or (b) give the loop
  targets a typed source, e.g. index the tuple and annotate, so the slot is never unknown. (b)
  is the root-cause fix if the mechanism holds; (a) is the established local idiom. Prefer (b) if
  the self-hosted compiler can type an indexed tuple read, otherwise (a).

### Implementation plan

1. Confirm the mechanism: build the self-host binary once (`python3 tools/selfhost_probe.py build
   <dir>` under memcap, ~15 min, 10 GB, integrator's job) and run `probe <dir>` on the corpus file.
   Then `dump-full` the self-hosted output and grep for `mojo_ascii_escape` in the `main` body;
   absence confirms that the `!a` arm is skipped.
2. Fix at `mojo/backend_gimple/emit_exprs.py::_lower_StringLiteral`'s main loop (~line 563), the
   same consumer `_fstring_sub_exprs` in `emit_infra.py` (~line 8621) reads. Apply the same change
   to both loops and to the `cpp_core.py` loop (`for kind, part_text, spec, conv in parts`, line
   1329, fed by `_parse_fstring_parts` at line 1312) only if the probe shows it too.
3. Regression test `test_gir_selfhost_worklist_part6.py` (new): the Done-when test as written
   above, plus a reference-path check that `dump-full` of `10_fstring_conversions.py` contains
   `mojo_ascii_escape` for the `!a` interpolations (this passes now, so it guards the reference
   path but cannot by itself show the self-host bug).

### Done-when correction

The Done-when command does not match the tool. `tools/selfhost_probe.py probe` takes the BUILD
DIRECTORY, not the binary, and prints `identical` / `DIFFERENT` per program, never `OK`. Change the
assertion to `identical` for `10_fstring_conversions`, and read `SELFHOST_OUT` as the directory
holding `mojo_selfhost`.

### Not verified here

The self-hosted binary was not built in this round (light-worker rule: a 15-minute, 10 GB build).
The mechanism above is inferred from source comments, not observed.

## Status (2026-12-10, round 2): Done-when test landed; fix still not landed

### Landed

- `test_gir_selfhost_worklist_part6.py`: the Done-when test, with the corrected assertion
  (`probe <SELFHOST_OUT> tools/pydiff_corpus/strings/10_fstring_conversions.py`, verdict line must
  read `identical`). It fails when `SELFHOST_OUT` is unset or holds no `mojo_selfhost`
  (verified: exit 1 with SELFHOST_OUT unset). It is not registered in `tools/suite.py`.

### Read this round (by source only; no self-host build)

- `gen` is an untyped parameter of `_lower_StringLiteral` (`emit_exprs.py:462`), so
  `parts = gen._parse_fstring_parts(val)` (`emit_exprs.py:531`) is an unknown-receiver call. The
  `-> list[tuple[str, str, str, str]]` annotation on the callee (`resolve_shared.py:2845`) does not
  reach that call site, so the four slots of `for _pk, _pv, _ps, _pc in parts` (`:542`) and
  `for kind, text, _spec, _conv in parts` (`:563`) are not typed by it. This is the same failure
  the callee's own docstring records for the old unannotated version.
- Candidate root-cause fix (b): annotate the call-site local, `parts: list[tuple[str, str, str, str]]
  = gen._parse_fstring_parts(val)`, in `_lower_StringLiteral`. NOT verified: nothing in the middle
  tier shows that an annotated local types a `for` tuple target on the self-hosted path. Check
  with `dump-full` on the self-hosted binary before landing it.
- Candidate (a), the idiom already used in the plain-literal loop (`_as_str(_pv2)`, `:549`), is
  the fallback if (b) does not type the loop targets.

### Next step (unchanged in substance)

1. Build once (`python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>`,
   integrator's job) and run `probe <dir> tools/pydiff_corpus/strings/10_fstring_conversions.py -v`.
   Expect `DIFFERENT`; the diff must show the `!a` / `!r` interpolations lowered as plain `str()`.
2. Apply (b) at the single call site in `_lower_StringLiteral`; re-probe. If still `DIFFERENT`, apply
   (a) to the `kind, text, _spec, _conv` loop only.
3. Only after the probe reads `identical` (and the `10_fstring_conversions` corpus file is OK), `git rm`
   this doc in the same commit and run `python3 tools/dangling_doc_refs.py --ratchet`.

## Status (2026-12-10, round 3): reference-path guard landed; self-host fix still not landed

### Landed

- `test_gir_selfhost_worklist_part6.py` gained an always-on `reference_guard()`: it runs
  `fire.py --dump-full` on a copy of `10_fstring_conversions.py` in a scratch dir and requires
  exactly 2 `mojo_ascii_escape (` calls (the two `!a` interpolations). It passes now (measured
  2026-12-10: 2 calls, 1.9 s, 0.1 GB) and guards the reference path against regression. It cannot
  show the self-hosted bug.
- The Done-when self-host check is unchanged: it still fails when `SELFHOST_OUT` is unset (verified:
  exit 1, message "SELFHOST_OUT is unset") and still needs a `mojo_selfhost` built by
  `tools/selfhost_probe.py build`.

### Not landed, and why

- The candidate fix (b) (annotate `parts: list[tuple[str, str, str, str]]` at the
  `gen._parse_fstring_parts(val)` call in `emit_exprs.py::_lower_StringLiteral`) is NOT applied.
  Nothing on this tree shows that an annotated local types a `for` tuple target on the self-hosted
  path (`resolve_shared.py` ~2270-2320 types unknown iterables as `int64_t`, and the annotation's
  reach into that path is unverified). Landing it unobserved risks a wrong-but-exit-0 self-host
  change, so it waits for the probe.

### Next step (unchanged, now the only remaining work)

1. Integrator: `python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>`,
   then `probe <dir> tools/pydiff_corpus/strings/10_fstring_conversions.py -v`. Expect `DIFFERENT`;
   confirm the `!a` / `!r` interpolations lower as plain `str()` by grepping the self-hosted
   `dump-full` for `mojo_ascii_escape` in `main`.
2. Apply (b) at the call site in `_lower_StringLiteral`; re-probe. If still `DIFFERENT`, apply (a)
   (`_as_str`-retag) to the `kind, text, _spec, _conv` loop in `emit_exprs.py` (~line 563).
3. Only once the probe reads `identical`: `git rm` this doc in the same commit, run
   `python3 tools/dangling_doc_refs.py --ratchet`, and register the test in `tools/suite.py`.

## Status (2026-12-10, round 4): candidate fix (b) landed; self-host effect NOT verified

### Landed

- `mojo/backend_gimple/emit_exprs.py::_lower_StringLiteral`: the call-site local is now annotated,
  `parts: list[tuple[str, str, str, str]] = gen._parse_fstring_parts(val)`. This is the candidate
  (b) from round 2. The annotation is a type-only change on the reference path.

### Measured

- Reference path unchanged: `fire.py --dump-full` of `10_fstring_conversions.py` before and after
  the edit gives byte-identical `.ci` files (`cmp`), with 2 `mojo_ascii_escape` calls both times.
- `test_gir_selfhost_worklist_part6.py` (the Done-when test): the reference guard passes; the
  self-host check FAILS with `SELFHOST_OUT is unset`, as designed. It cannot pass in a light
  worker, which cannot build the self-hosted binary.

### Not verified (integrator's job)

- Whether the annotation types the loop targets on the self-hosted path. The mechanism is still
  inferred, not observed.

### Next step

1. Integrator: `python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>`,
   then `probe <dir> tools/pydiff_corpus/strings/10_fstring_conversions.py -v`, then
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part6.py`.
2. If the probe still reads `DIFFERENT`, apply (a) (`_as_str` re-tag of `_conv`/`_spec`) to the
   `kind, text, _spec, _conv` loop in `emit_exprs.py` (~line 568) and re-probe.
3. Only once the probe reads `identical`: `git rm` this doc in the same commit, run
   `python3 tools/dangling_doc_refs.py --ratchet`, and register the test in `tools/suite.py`.
- Quick test not completed: `test_gimple.py` (18k lines, no case filter) ran for over 10 minutes
  under `memslot --gb 8` with no result and was stopped by hand before it reported. This is NOT a
  pass. The integrator should run it, or the `_lower_StringLiteral` f-string cases, on a gate.

## Status (2026-12-10, round 5): round-4 annotation REVERTED (its mechanism is wrong); real gap located by source

### Reverted

- The `parts: list[tuple[str, str, str, str]]` annotation in `emit_exprs.py::_lower_StringLiteral`
  (round 4, fc0af9d04) is removed. It cannot type the loop slots: a local's annotation does not
  record per-slot tuple types. The loop's targets are typed from `gen._tuple_slot_types[<list>]`
  (`loops_shared.py::_tuple_unpack_slot_elems`), and a `VarDecl` only copies that record from a
  source name that already has one (`emit_stmts.py::_gen_stmt_VarDecl`). Nothing records one for
  this call result. The reverted file is byte-identical to the round-3 parent.

### Measured / read (source only; no self-host build)

- `_tuple_unpack_slot_elems` with no per-slot record falls back to ONE pair type
  (`_nested_elem_types[list]`, default `int64_t`) for every slot. So all four slots of
  `for kind, text, _spec, _conv in parts` take the same type, and that type is the int word.
  `_gen_for_list` then declares the slots as `_dyn_word_locals` (kind-aware reads), so `_conv == 'a'`
  is a comparison on a word, not on the `str` it should be.
- The only writer of a per-slot record for a CALL RESULT is `emit_calls.py` (~16597):
  `_tuple_slot_types[t] = _return_slot_types[fname]`. `_return_slot_types` is filled from a body's
  own `return a, b` literal. The annotation table that exists for signatures,
  `funcs_shared.record_annotated_tuple_slots` (`_return_ann_slot_types`), accepts only a `tuple[...]`
  head. A `list[tuple[...]]` return, which is what `_parse_fstring_parts` declares, records NOTHING.
  So the `_conv` slot has no declared type at the one place it could get one.
- Mechanism (inferred from source, NOT observed on the self-hosted binary): `_parse_fstring_parts`
  returns a list of tuples; its caller's loop therefore has no per-slot type; the `!a` / `!r` arms
  compare a boxed word. This is consistent with the symptom but must be confirmed by the probe.

### The fix to make (next round; not landed here)

1. In `funcs_shared.record_annotated_tuple_slots`, accept a `list[tuple[A, B, ...]]` return
   annotation and record its per-slot types in a SEPARATE table (for example
   `_return_ann_row_slot_types[key]`), so the existing `tuple[...]` meaning (a tuple's own slots,
   read by `a, b = f()`) keeps its meaning. Do not merge the two.
2. At the call site (`emit_calls.py`, next to the `_return_slot_types` write ~16597), when the callee
   has a row record, set `gen._tuple_slot_types[t]` to it. This is the same representation a
   heterogeneous tuple-literal list already uses (`_lower_list_literal`), so `_tuple_unpack_slot_elems`
   reads it unchanged.
3. Quick test (reference path, runs in seconds): a small module whose function is annotated
   `-> list[tuple[str, str, str, str]]`, called from a `for` loop, asserting the recorded row slot
   types (`gen._tuple_slot_types` on the call's result) are `['char *', 'char *', 'char *', 'char *']`.
   It fails before step 1 (nothing recorded). Put it in `test_gir_selfhost_worklist_part6.py`.
4. Blast radius (integrator's gate): every `list[tuple[...]]`-returning function changes its
   loop-slot types. `module_gen.py` (~16319, ~21589) and `emit_calls.py` (~8874) document slots that
   were boxed on purpose for other shapes, so the stdlib compile must be compared
   (`skip` count and `U` count) before landing.
5. Then the integrator's probe: `python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py
   build <dir>`, `probe <dir> tools/pydiff_corpus/strings/10_fstring_conversions.py -v`, and
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part6.py`. Delete this doc only when that
   reads `identical`.

### Quick tests this round

- `python3 test_gir_selfhost_worklist_part6.py` under `memslot --gb 8`: reference guard passes
  (peak 0.1 GB); the self-host check fails with `SELFHOST_OUT is unset`, as designed (exit 1).
- `test_runtime_diff.py` was started and stopped by hand after it ran past 10 minutes under
  `memslot --gb 8`: it compiles the whole corpus, too heavy for a light worker. NOT a pass. The
  integrator should run it. The revert is type-only and leaves the reference `.ci` unchanged.

## Status (2026-12-10, round 6): row-annotation fix landed (reference-path effect measured); self-host effect NOT verified

### Landed

- `mojo/middle/funcs_shared.py::record_annotated_tuple_slots`: a `-> list[tuple[A, B, ...]]`
  annotation now records its row's per-slot C types in a SEPARATE table,
  `gen._return_ann_row_slot_types[key]` (declared in `gimple_codegen.py`). The `tuple[...]` meaning
  of `_return_ann_slot_types` is unchanged; the parsing is shared in `_annotated_tuple_slot_types`.
- `gimple_codegen.py::GimpleGen._lower_call`: after `ggc._lower_call`, a call whose callee key
  (`emit_exprs.callee_ret_key`: free name, or `Struct_method` on a TYPED receiver) has a row record
  sets `self._tuple_slot_types[result]` to it. That is the representation `_tuple_unpack_slot_elems`
  reads for `for a, b in f()`, so the loop slots are typed `char *` instead of the int64_t default.
- Regression: `test_gir_selfhost_worklist_part6.py::row_slot_guard()` (always on, in-process). It
  compiles a `-> list[tuple[str, str, str, str]]` program and requires `char * conv;` in the C.

### Measured

- Before the fix: `conv` is `int64_t conv;` (both a free function and a struct method). The guard
  FAILS with "loop slot conv is not declared char *". Verified by reverse-applying the two-file
  fix patch, running the guard, and re-applying.
- After the fix: `char * conv;` for the free-function probe, the typed-receiver method probe, and
  an untyped-parameter call whose receiver the reference infers. `fire.py run` output unchanged
  (`ascii t` / `other expr`). The row guard and the reference guard pass;
  `test_gimple_list_repr_precedence.py` passes.
- Recorded-table note: `_run_pipeline` clears every private per-compile dict on the generator it
  returns, so the table cannot be read after compile; the test therefore asserts the emitted C.

### Not verified (integrator's job)

- The self-host target is still unobserved. The real call site (`gen._parse_fstring_parts(val)` in
  `emit_exprs.py::_lower_StringLiteral`) has an UNTYPED `gen`; `callee_ret_key` resolves a method
  only on a typed receiver, so on the self-hosted path this call may still not reach the hook. If the
  probe still reads `DIFFERENT`, the next step is to type the receiver of that call (give the
  `_lower_StringLiteral` parameter its class) so `callee_ret_key` resolves, rather than to re-annotate
  a local (round 4, reverted in round 5).
- Blast radius: every `-> list[tuple[...]]` callee now types its loop slots. `module_gen.py`
  (~16319, ~21589) and `emit_calls.py` (~8874) document slots boxed on purpose for other shapes. The
  stdlib compile (`skip` count, `U` count) must be compared before this is trusted.

### Next step

1. Integrator: stdlib compile (`skip` and `U` counts before/after).
2. Integrator: `python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>`,
   then `probe <dir> tools/pydiff_corpus/strings/10_fstring_conversions.py -v`, then
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part6.py`.
3. Only once the probe reads `identical`: `git rm` this doc in the same commit, run
   `python3 tools/dangling_doc_refs.py --ratchet`, and register the test in `tools/suite.py`.

## Status (2026-12-10, round 7): untyped-receiver hypothesis measured on the reference path; no code change

### Measured

- Reference compile (`gimple_codegen._run_pipeline`, memslot 8 GB, 0.1 GB peak) of a program whose
  helper takes an UNTYPED `gen` and runs `for kind, text, spec, conv in gen.m(val)` over a method
  annotated `-> list[tuple[str, str, str, str]]`, called as `h(g, "x")` from `main`: the loop's
  `conv` IS declared `char * conv;`. So on the reference path an untyped receiver still reaches the
  row hook (the reference infers the receiver's class from the call site).
- Consequence: the reference guard cannot discriminate the self-host gap. Whether the round-6 hook
  fires on the self-host compile of `emit_exprs.py::_lower_StringLiteral` is decided by how the
  self-hosted compiler types `gen` there, and that is observable only in the integrator's
  `selfhost_probe.py build` + `dump-full`. Not reproduced in-process.
- Quick tests this round: `test_gir_selfhost_worklist_part6.py` (reference guard and row guard
  pass; the self-host check fails with `SELFHOST_OUT is unset`, as designed) and
  `test_gimple_list_repr_precedence.py` (PASS).

### Next step (unchanged)

1. Integrator: stdlib compile (`skip`, `U` counts), then the self-host probe and
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part6.py` (see round 6).
2. If the self-hosted `dump-full` shows `conv` still boxed, the untyped `gen` is the reason: type the
   receiver in `_lower_StringLiteral` so `callee_ret_key` resolves on the self-host path, and add an
   in-process guard that uses a `gen: <Class>`-typed parameter (the reference inference hides the
   untyped case, so the guard must not rely on it).
3. Delete this doc only once the probe reads `identical`.

## Status (2026-12-13, round 8): both split halves confirmed landed; parallel cpp-path consumer fixed; self-host probe still owed

### Ancestry (verified on this tree, base `beca55934`)

- Part 1 (annotate `gen` in `_lower_StringLiteral`): `7f2ea7f3d`, landed as `6aa8ab5bf` — both ancestors.
- Part 2 (re-tag `_spec`/`_conv` with `_as_str`): landed as `b4943719c` — ancestor.
- Strengthened guards `9d9f60796` (part 1) and `6e9bcae80` (part 2 ordering) — both ancestors.
  The split halves' own docs were deleted with their fixes; this parent doc is the remaining
  probe-and-delete step, as its SPLIT line records.

### Landed this round

- `mojo/backend_gimple/cpp_core.py::_cpp_string_literal_expr` — the parallel consumer round 1
  step 2 flagged, which had neither half of the landed fix: its `gen` was unannotated, its main
  loop (`for kind, part_text, spec, conv in parts`) passed `conv`/`spec` unread to
  `_cpp_stringify_operand` (where `conv in ('r', 'a')` decides the `!a` arm) and
  `_cpp_apply_fstring_spec`, and its plain-literal loop concatenated `_pv2` unretagged. Now:
  `gen: gimple_codegen.GimpleGen` (part-1 mirror; `from __future__ import annotations` + existing
  import, no new cycle), `spec = _as_str(spec)` / `conv = _as_str(conv)` at the top of the loop
  body (part-2 mirror), and `plain += _as_str(_pv2)`. All CPython-identity on the reference path.
- `test_gir_selfhost_worklist_part6.py::cpp_core_guard()` — always-on structural guard (gen
  annotation, spec/conv re-tags precede any read, plain-loop `_pv2` re-tag), wired into `main()`
  alongside the reference and row-slot guards. Measured: FAIL before this change
  (`gen parameter is not annotated GimpleGen`), PASS after.

### Measured this round (each heavy run under `tools/memslot.py --gb 8` unless noted)

- `test_gir_selfhost_worklist_part6_part1.py` PASS; `test_gir_selfhost_worklist_part6_part2.py`
  PASS; `test_fstring_conversion_frees_fresh_operand.py` PASS (exit 0).
- `test_gir_selfhost_worklist_part6.py`: reference guard, row-slot guard and the new cpp-core
  guard all pass; then FAIL `SELFHOST_OUT is unset`, as designed (exit 1).
- Reference repro: `fire.py run` of `tools/pydiff_corpus/strings/10_fstring_conversions.py` is
  byte-identical to CPython, including `'\xe9'` for `'é'!a`.
- Cpp path vs CPython (the new locus, reference side):
  `test_gimple_generator_runner.run_cpp_path_fstring_conversion_tests()` and
  `run_cpp_path_fstring_container_variable()` — 2 passed, 0 failed (`!a`/`!r`/`!s` in a generator
  body; peak 0.2 GB).
- `python3 tools/dangling_doc_refs.py --ratchet`: exit 0, no file gained a citation.
- Stdlib compile (`python3 tools/suite.py stdlib`, required for a `mojo/backend_gimple/` touch):
  first run RESOURCE-capped (`stdlib-syntax` killed at its 4 GB ceiling, peak 4.1 GB — no verdict);
  rerun with `MEMLIMIT_GB=8`: `stdlib-syntax` PASS (exit 0, peak 2.8 GB), 1 passed / 0 failed;
  `stdlib-dylib` DISABLED (not run; its bug doc is the switch), so the dylib `skip`-count
  comparison could not be made this round.

### Not verified (unchanged in substance)

- The self-host probe was not run this round: no `mojo_selfhost` was built (machine system-used
  measured 100–113 GB throughout against the 96 GB memslot budget, so a 24–30 GB build admission
  stalls in queue; the build remains the integrator's step, per rounds 5–7). The cpp-path fix
  above is therefore inferred from the identical source shape (untyped `gen`, same 4-tuple
  unpack), not observed on the self-hosted binary — the same epistemic status the emit_exprs
  halves had until their probe.

### Next step (exact, integrator side)

1. `python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>`, then
   `probe <dir> tools/pydiff_corpus/strings/10_fstring_conversions.py -v`, then
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part6.py`. The corpus program covers
   the ordinary (`emit_exprs`) path; for the cpp path, also probe a generator body containing
   `f"{s!a}"` through the built binary and check its `.ci` carries `mojo_ascii_escape`.
2. Only once the probe reads `identical`: `git rm` this doc in the same commit, run
   `python3 tools/dangling_doc_refs.py --ratchet` (fixing the SPLIT line in the hard parent and
   the README table row), and register `test_gir_selfhost_worklist_part6.py` in `tools/suite.py`.
