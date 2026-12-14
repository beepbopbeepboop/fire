SPLIT: GIR_selfhost_worklist-part8-part3 (part 1, the ordinary-call by-name binding, is fixed; part 2, keyword-only spread shapes, is fixed with `test_gir_selfhost_worklist_part8_part2.py`; its defaulted-fixed-parameter sibling, a spread into `*extra` past a defaulted fixed parameter, is fixed with `test_gir_spread_fixed_default_star_extra.py`)
# GIR self-host worklist part 8: `*extra` slot padded with 0

Split from `GIR_selfhost_worklist` (hard). In the compiled path, a `*extra` varargs parameter that
receives no arguments (or fewer than the slots reserved for it) is padded with `0`, so the function
sees a spurious `0` element where CPython sees an empty tuple.

Affected corpus program: `params/30_kwargs_dict_collect.py`.

## Goal

Make a `*extra` parameter's slot hold exactly the extra positional arguments, with no padded zero,
so `params/30` prints what CPython prints.

## Acceptance

- `params/30_kwargs_dict_collect.py` is OK under the self-hosted binary.
- A call with no extra positional arguments gives an empty `extra` (length 0), measured in the
  generated code, not inferred.
- The doc names the function that reserves the varargs slots and the line where they are zero-filled.

## Done when

New test `test_gir_selfhost_worklist_part8.py` (added, see Status). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/params/30_kwargs_dict_collect.py`
and asserts the probe's match verdict, which is `identical` (the self-hosted `--dump-full` `.ci`
equals the reference `.ci`), not `OK` as first written. It fails when `SELFHOST_OUT` is unset.

## Notes

- Compare with `params/31_varargs_sum.py` (also in the corpus); if it passes, the defect is only in
  the case where `*extra` is combined with keyword collection. Record which.
  NOT MEASURED yet, and it needs the self-hosted binary for the comparison.

## Status (2026-12-10): planning guide, nothing on the self-hosted path changed yet

Why no fix landed this round: the defect is only observed on the SELF-HOSTED binary, and the
measurement that decides it (`selfhost_probe.py probe`) needs a ~15 min / ~10 GB `build`, which a
light worker may not run. The reference path does NOT reproduce it, so there is no reference-side
failure to fix.

### Measured

- Reference generator, `gimple_codegen.compile_to_gimple(src, do_imports=False)` on params/30: all 7
  `configure(...)` calls pass a `mojo_list_new()` as `extra` (empty for `configure("a")`, `[2, 3]`
  for `configure("c", 1, 2, 3, ...)`, `[8]` for `configure("g", *[9, 8], ...)`). No zero-filled list.
- `python3 fire.py run params/30` (reference) prints the same values as CPython, except the list
  repr: `extra 0 []` vs CPython `extra 0 ()`. That tuple-vs-list difference is a separate, existing
  gap (the `*extra` tuple marking), not the padded zero. Note the probe compares `.ci` text, not stdout.
- Defaults table for `configure`: `_func_param_defaults['configure_5ad6d8']` = `[retries=3,
  verbose=False]` (2 entries). The C signature has 5 slots: `(name, retries, extra, verbose, options)`.
- In the reference, the star slot is filled upstream by `_pack_vararg_trailing_params`
  (`mojo/backend_gimple/emit_calls.py:13820`), so `_lnc_pad_args` is never entered for these calls
  (its entry guard is `emit_calls.py:16190`, `len(arg_pairs) < len(expected_params)`).

### Where the zero comes from (candidates, by reading)

1. `mojo/backend_gimple/emit_calls.py` `_lnc_pad_args` (~line 14937), the padding loop. Its last two
   arms pad an unfilled slot with `('int', '0')` (~line 15030) or a typed null `(_pct, '0')`.
   Its default lookup is WRONG for this shape: `_first_dflt = len(expected_params) - len(_dflts)`
   (~line 14985) assumes the defaults are the contiguous tail of the C slot list. With the
   `*extra` slot in the middle, `retries` (slot 1) gets no default, so it pads `0` instead of `3`;
   `verbose` (slot 3) gets `_dflts[0]`, which is `retries`'s `3`; the list slot (slot 2) gets a
   typed NULL. That is a real defect, reproducible by reading, and it is a plausible source of the
   self-hosted `0`.
2. `_pack_vararg_trailing_params` (`emit_calls.py` ~line 13900): `_trailing_pairs.append((_tpt, '0'))`
   pads a trailing keyword-only parameter that has no default and no kwarg.
3. The self-hosted-only part: the packing in (1)'s caller is skipped when the sentinel is not found,
   per the comments in `_pack_vararg_trailing_params` (its lookup order is
   `_vararg_trailing_param_types`, then `_mangled_signature_ctypes`, then `func_param_types`). Which
   of these the self-hosted binary sees is NOT measured.
4. Slot reservation (the function the acceptance asks for): `mojo/backend_gimple/module_gen.py`
   ~lines 16461-16492 writes `_func_vararg_slot[name] = _star_i` (the star slot's own C index).
   Call-site consumers: `emit_calls.py` ~466 and ~13638, `emit_infra.py` ~12518-12530 (argument
   boxing, which already re-indexes names around the star slot).

### Decision needed

None for the reference path. For the self-hosted path, the next step is the measurement:

### Plan (next round)

1. Measure: `python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>`
   (one build, ~15 min, ~10 GB; integrator-run if the round is light), then
   `python3 tools/memcap.py --limit-gb 24 -- python3 tools/selfhost_probe.py probe <dir> -v tools/pydiff_corpus/params/30_kwargs_dict_collect.py`.
   The `-v` diff shows the `extra` line of the self-hosted `.ci`. Also run `params/31` for the Notes.
2. Confirm which candidate: in the self-hosted `.ci` for `configure`, is the list argument `(MojoList *)0`,
   `0`, or `mojo_list_new()`? And which packing arm ran (`_pack_vararg_trailing_params` vs
   `_emit_call`'s `'...'` arm), by adding a one-line trace of `_vararg_ptypes` in that function and
   rebuilding only if the trace is needed.
3. Fix (regardless of which candidate the self-host hits; the reference-side defect (1) is real):
   - In `_lnc_pad_args`, map each padding slot to its parameter NAME through `_func_param_names`
     re-indexed around `_func_vararg_slot` (the same re-index as `emit_infra.py` ~12519-12530), and
     look up the default BY NAME in `_func_param_defaults`. Drop the `len(expected_params) - len(_dflts)`
     tail assumption.
   - A slot equal to `_func_vararg_slot[fname]` pads with an EMPTY list (`mojo_list_new()`, marked as
     a tuple like the packed case), never `0` and never NULL.
   - Make the `_pack_vararg_trailing_params` fallback `(_tpt, '0')` use the keyword-only default by name.
4. Test: `test_gir_selfhost_worklist_part8.py` (the Done-when test, added). Add a reference-side
   regression next to the `test_gimple*.py` cases for this area: the `configure` shape above, with a
   call that reaches `_lnc_pad_args` (the `_pack_vararg_trailing_params` no-op simulation in
   `.tmp/sim_nopack2.py` is the way to reach it, though the reference still did not reach the loop
   for params/30 in that simulation: the entry guard at `emit_calls.py:16190` must be checked first).
   Its assertion: the generated C for `configure("a")` passes an empty `mojo_list_new()` as `extra`,
   and `retries` gets `3`, `verbose` gets `False`.
5. Done when: the Done-when test passes with `SELFHOST_OUT` set, and the doc is deleted with
   `dangling_doc_refs.py --ratchet` in that same commit.

## Status (2026-12-13): reference-side fix landed (8cb45b5f2 on work/a20n19-gir-selfhost-worklist-part8); self-host probe still open

Partial fix (plan step 3, bullets 1-2 as they apply to the current tree).
The tail-index default lookup of candidate (1) was already superseded
before this round: both padding loops now look defaults up BY NAME through
`_callee_slot_layout` (`_lnc_pad_args` in `mojo/backend_gimple/emit_calls.py`,
its statement twin in `mojo/backend_gimple/emit_stmts.py`), falling back to
the tail index only when the layout is unknown. What remained, and landed:

- **Concrete vararg slot pads an empty tuple, never 0/NULL.** In both
  padding loops, a slot that IS the `*args` slot (`_callee_slot_layout`'s
  star index, `_func_vararg_slot` as fallback) whose declared type is the
  concrete `MojoList *` now pads with `mojo_list_new()` marked as a tuple
  (`_mark_varargs_pack`), instead of falling through to the typed-null/0
  pad. The `'...'` sentinel slot keeps its existing skip (the `_emit_call`
  sentinel arms insert the pack downstream). A keyword spelled like the
  pack (`extra=9`) is deliberately NOT consumed into this slot; it still
  routes to the `**kwargs` slot, as CPython does. Slot reservation locus
  (acceptance): `module_gen.py` writes `_func_vararg_slot[name] = _star_i`;
  the zero-fill locus was the generic pad at the end of `_lnc_pad_args`
  (`(_pct, '0')` / `('int', '0')`), now unreachable for the vararg slot.
- **`_pack_kwargs_slot_call` marks its pack as a tuple**, after the fills,
  matching every other pack site. Measured in generated code: for
  `configure("a")` the `extra` temp is now `mojo_list_new()` +
  `mojo_mark_as_tuple(...)` (before: `mojo_list_new()` only).

Measured this round (reference path):

- `params/31_varargs_sum.py`: every call packs `mojo_list_new()` +
  `mojo_mark_as_tuple(...)` — the sentinel route, untouched by this change.
  So the defect is NOT "only when `*extra` is combined with keyword
  collection" on the reference path; plain `params/30` shapes also pack an
  empty list there. No reference program probed (plain, bare-statement,
  runtime `*xs`, `**`-only, mixed, two-spread) reaches the new pad arm --
  the packers/binders own them all -- which is consistent with candidate
  (3): the arm is the guard for the self-hosted binary declining a packer.
- New `test_gir_part8_vararg_slot_empty_pack.py`: 5 params/30-shaped cases
  compiled and run against CPython stdout (no-extra value call, extras +
  kws, bare statement, `extra=9` routing to `**options`, keyword-only
  default) -- all pass. Siblings still pass:
  `test_gir_spread_fixed_default_star_extra.py` (10 cases),
  `test_gir_selfhost_worklist_part8_part2.py` (4 cases), part3 (PASS).
- `python3 tools/suite.py stdlib`: exit 0 (`stdlib-syntax` ok;
  `MEMLIMIT_GB=8` rerun after a first RESOURCE cap at the 4 GB ceiling;
  `stdlib-dylib` remains DISABLED by its own pre-existing doc switch).

What remains (why this doc stays): the Done-when test
`test_gir_selfhost_worklist_part8.py` needs the self-hosted binary
(`tools/selfhost_probe.py build`, ~15 min/~10 GB) and asserts probe
verdict `identical` for `params/30`; that build was not run this round
(memslot contention: 9-11 admissions ahead throughout). Next round: build
once, run the Done-when test with `SELFHOST_OUT` set; if `identical`, the
remaining step is only deleting this doc with
`python3 tools/dangling_doc_refs.py --ratchet` clean in the same commit.
Unrelated observation, not pursued: a `fire.py build` link-mode binary of
`params/30` aborted at startup on a missing stdlib dylib symbol
(`_typing_Literal`, one stdlib module skipped in that build); the
gimple-harness route above is clean.

## Status (2026-12-14, a20n292 lane): reference regression since 8cb45b5f2 fixed; self-host probe still open

Branch `work/a20n292-gir-selfhost-worklist-part8`, base `6ef918ee4`.
The 2026-12-13 reference fix (`8cb45b5f2`) is an ancestor of HEAD, but the
reference half was NOT green fresh today: `tools/pydiff.py` on
`params/30_kwargs_dict_collect.py` reported WRONG -- the last call,
`configure("g", *[9, 8], **{"x": 1})`, printed `verbose True` for the
`False` keyword-only default (every other line, including `extra 1 (8,)`,
matched CPython; `params/31` was OK). Bisected in a baseline temp worktree:
OK 2/2 at `8cb45b5f2`, OK at `2588d63f3^`, WRONG at `2588d63f3` (a20n92,
which admitted the kwonly-after-pack shape to `_try_lower_call_with_dict_spreads`).

Root cause, measured in generated code for `configure("g", **{"x": 1})`:
the binder bound `verbose` through `mojo_dict_pop_tagged` (already the
tagged word: hit answered boxed by kind, miss answered the binder's boxed
default), but `_pop_spread_param` never marked that temp tagged, so
`_box_param_call_args`' omitted-argument arm boxed it a second time by the
default node -- `_t29 = mojo_box_from_bool(_t25)` over the pop result --
and a box is nonzero, hence `True`. The same double-box broke the sibling
pin's `dict_spread_false` case (a `False` supplied by the dict).

Fix landed (`mojo/backend_gimple/emit_calls.py`): `_pop_spread_param`'s
tagged arm now calls `gen._word_mark_tagged(_val)` on the pop result, the
same guard `_kwonly_slot_from_dict_or_default` uses for its slot. The
other two `_pop_spread_param` callers pass `tagged=False` and are untouched.
Pin extended: `test_gir_part8_vararg_slot_empty_pack.py` gains
`star_and_dict_spread_kwonly_default` (params/30's `g` call verbatim) and
`dict_spread_false_hit`; 7/7 cases pass. Siblings green fresh:
`test_gir_selfhost_worklist_part8_part2.py` (4 cases, was 1 FAIL before
the fix), `test_gir_selfhost_worklist_part8_part3.py` (PASS),
`test_gir_spread_fixed_default_star_extra.py` (10 cases). Pydiff fresh:
`params/30` + `params/31` = `2 programs: OK 2`, exit 0.

Compiled-path verification for the fix above (this lane): the a20n92 pin
`test_gir_selfhost_worklist_part2_part4.py` prints reference 6/6 and
compiler 49/49 PASS (fails only on unset `SELFHOST_OUT`, by design);
`test_dict_spread_tagged_default.py` 24/24 engine outputs agree;
`python3 tools/suite.py stdlib-syntax` exit 0 (peak 4.4 GB, the registry's
measured class); `python3 tools/suite.py gimple` 498 passed / 1 failed --
the sole failure, `dict_subclass_method_override_wins_over_delegation`
(gcc implicit declaration of `Sub_keys`), reproduces byte-identically in a
baseline temp worktree at `6ef918ee4` and is annotated by the suite itself
as previously seen (`bugs/gate-gimple-lint.md`); it is not from this fix.

What remains (why this doc stays): the Done-when test
`test_gir_selfhost_worklist_part8.py` still needs a self-hosted binary
built from this tree and its probe verdict `identical` for `params/30`;
with `SELFHOST_OUT` unset it fails by design (exit 1, re-verified today).
The one gb30 build attempt this round
(`tools/memslot.py --gb 30 --minutes 60 -- python3 tools/selfhost_probe.py build <dir>`)
was never admitted: after 55 minutes queued its log held only
`memslot: a20n292-selfhost-build wants 30.0 GB; 84.0 of 96.0 in use, 4 ahead in line; system used 62.2 GB (cap 120.0): waiting`,
so the lane terminated its own wrapper tree by exact pid (bash + memslot,
identified by a `ps` tree walk) and no binary was produced; no probe ran
and none is `identical`. A sibling/CAS binary is never proof, and the
known fleet blocker (the deleted CODEGEN self-host gcc-failures bug doc; fixed in 0df15425b)
(implicit-declaration family) remains the expected build wall once
admitted. Next round: once that blocker lands, build once under a gb30
memslot, run the Done-when test with `SELFHOST_OUT` set; on `identical`,
delete this doc with `python3 tools/dangling_doc_refs.py --ratchet` clean
in the same commit.

## Status (2026-12-14, a20n363 round 2): reference half fresh-green; fleet green still unreported, no gb30, doc stays

Branch `work/a20n363-gir-selfhost-worklist-part8`, tree `62ae1ba77`.
No compiler code changed this round (docs-only Status), so no
stdlib-syntax / test_gimple verdict is owed. Reference-side fixes
`8cb45b5f2` and `2e6305b70` and the scan fix `b4c7e0669` (landed
`237042a19`) are all ancestors of HEAD (verified by ancestry).

Regression gate, checked first: the selfhost-build-regressed doc's
latest Status is the a20n304 round (branch
`work/a20n304-codegen-selfhost-build-regressed`): scan fix
`b4c7e0669` landed in `237042a19`, fleet gb30 confirmation still
pending. The confirmation lane's branch
`work/a20n320-codegen-selfhost-build-regressed` still tips at
`237042a19` with no landing beyond it and no fleet-green report.
This round's scope permits a gb30 build only on a reported fleet
green on master, so no gb30 build was attempted, no sibling
same-base build was duplicated, and no probe verdict is claimed
(no sibling/CAS binary used). Latest fleet-form errors on record
remain the pre-scan-fix family at base `828400795` (lane a20n296
on that regression branch), first diagnostic verbatim:
`'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound to a container or pointer value (container value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type; no representation holds both; refused`,
followed by the implicit-declaration family. Recorded there, not
re-measured this round, and stale-base for this tree.

Cheap scan-fix check at this base: per-module dump of
`mojo/backend_gimple/emit_calls.py` under a gb8 memslot exits 0,
peak 0.7 GB, produces a 23,184,196-byte `.ci` with no dump stderr
(the `full_arg_pairs` refusal does not reproduce per-module).
Per-module clean is not fleet green; fleet-form behaviour remains
the confirmation lane's to report.

Reference half, re-run fresh this round:

- Done-when test `test_gir_selfhost_worklist_part8.py` with
  `SELFHOST_OUT` unset: FAIL (exit 1) naming only that variable,
  by design -- the self-hosted half not run, not a reference
  failure.
- Part2 pin `test_gir_selfhost_worklist_part8_part2.py`: `OK: 4
  spread-call cases match CPython`, exit 0.
- Reference pin `test_gir_part8_vararg_slot_empty_pack.py`: `OK: 7
  vararg-empty-pack cases match CPython`, exit 0.
- `python3 tools/pydiff.py
  tools/pydiff_corpus/params/30_kwargs_dict_collect.py
  tools/pydiff_corpus/params/31_varargs_sum.py`: `2 programs: OK
  2`, exit 0.

Ratchet at base, before this edit: exit 0 (no file gained a
citation of a deleted doc); the 2026-12-14 a20n292 entry above
already names fix `0df15425b` by hash and needed no rewrite.

Exact next step: once the regression doc reports fleet green on
master, one fresh fleet-form gb30 build from that tree
(`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py
build <out-dir>`, absolute out-dir, no nested memcap, flags never
used as the out-dir), then the Done-when test with `SELFHOST_OUT`
set requiring probe verdict `identical` for `params/30`; only on
observed `identical` delete this doc in the same commit with
`python3 tools/dangling_doc_refs.py --ratchet` at zero NEW. This
doc is NOT deleted this round. Not run, by lane scope: gate /
bootstrap / native / full check, and no gb30 (gate above).
