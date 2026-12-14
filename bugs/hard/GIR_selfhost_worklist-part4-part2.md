SPLIT: GIR_selfhost_worklist-part4-part2-part1

# GIR self-host worklist part 4, part 2: tuple-literal `_RuntimeKinded` tag and read-side marker (strings/20)

Split from `GIR_selfhost_worklist-part4` (hard): containers holding `None`/`bool` take the
generic repr path in the self-hosted compiler because the `_RuntimeKinded` tag is lost when
compiled. This part owns only the TUPLE-literal producers and only `strings/20`.

## Goal

Make the self-hosted compiler keep the runtime-kinded tag (and the read-side slot-kinds
mark) on a tuple literal built by `_lower_tuple_literal`, so `repr((None,))`,
`repr((True, 2.5))` and `repr((1, (2,), [3]))` route through `mojo_repr_list_kinds`
exactly as the reference does.

## Measured (2026-12-10, reference `compile_to_gimple`, traced `_list_repr_fn`)

- `repr((None,))`: reference answers `mojo_repr_list_kinds` ONLY through the
  `isinstance(..., _RuntimeKinded)` branch of `emit_infra.py::_list_repr_fn` (~8954):
  `_elem_stored` is None (the tuple twin of the list's no-store-for-`None` guard,
  `emit_exprs.py` ~12914), `_word_is_runtime_kinded` is False, and
  `_struct_slot_kinds[t]` is the placeholder from the `None`-literal arm
  (`emit_exprs.py` ~13035). Compiled, that `isinstance` is False (the placeholder lowers
  to a sentinel 0; see `emit_infra.py` ~8948) and the tuple takes the generic path.
- `repr((True, 2.5))`: reference answers via the FIRST branch (`_word_has_slot_kinds`
  True, `_elem_stored == 'double'`, no `_struct_slot_kinds` entry, `_tuple_slot_types`
  `['int', 'double']`). This shape is the control: it shows which facts the first branch
  needs if the compiled compiler loses the second branch's tag.
- The tuple read-side marker condition at `emit_exprs.py` ~13155,
  `len(set(_tkinds)) > 1 or _has_spread`, lacks the `'n' in _tkinds` arm its list twin
  has (~11821) — a homogeneous `(None,)` gets no marker from that condition at all and
  relies entirely on the append arms' marks.

## Acceptance

- `strings/20_tuple_repr.py` is `identical` under
  `tools/selfhost_probe.py probe <SELFHOST_OUT>`.
- The self-hosted `.ci` for `repr((None,))` calls `mojo_repr_list_kinds`, not
  `_mojo_repr_list`; `(True, 2.5)` keeps its kinds routing (no regression to the generic
  path or to a uniform helper).
- Every `_RuntimeKinded` assignment in `_lower_tuple_literal` (box-word arm ~13025,
  `None`-literal arm ~13035, not-provably-int arm ~13051) is paired with
  `gen._word_mark_runtime_kinded(t)` on the same value (via the one helper part 1 may
  introduce beside `_RuntimeKinded` in `emit_infra.py`, if it has landed; otherwise the
  same open-coded pairing `emit_resolve.py` ~6424 already uses — do not invent a third
  spelling), and the read-side marker condition reaches parity with the list twin for a
  `None`-bearing tuple. Do not add a second repr dispatch path beside `_list_repr_fn`.

## Done when

New test `test_gir_selfhost_worklist_part4_part2.py` (added by this part). It runs
`python3 tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/strings/20_tuple_repr.py`,
asserts the verdict for `20_tuple_repr` is `identical` (exit 0), and asserts the probe's
`.ci` contains `mojo_repr_list_kinds (` calls for the `(None,)` and `(True, 2.5)` values.
Run: `SELFHOST_OUT=<built self-host dir> python3 test_gir_selfhost_worklist_part4_part2.py`.
It fails (not skips) when `SELFHOST_OUT` is unset.

## Notes

- The shared `_append_container_word_element` helper (`emit_exprs.py` ~12250) is owned by
  part 1 (`GIR_selfhost_worklist-part4-part1`); this part's tuple arms are the three
  assignments inside `_lower_tuple_literal` itself. If part 1 has not landed, pair the
  tuple sites the same way and say so in the commit — do not duplicate a helper.
- `str(make_pair(3, "x"))` in the same corpus file exercises a RETURNED tuple; if the
  probe still differs only there after the literal arms are paired, that is the
  return-side slot-kinds publish (`gen._return_value_slot_kinds`), not this part — record
  it in this doc's Status rather than widening the fix.
- Re-read `test_gimple_list_repr_precedence.py` first: its precedence cases are the
  contract `_list_repr_fn`'s branch order must keep.

## Status

**2026-12-10, partial (reference-path half landed; self-host acceptance NOT run).**

Landed in `mojo/backend_gimple/emit_exprs.py::_lower_tuple_literal`:
- The three `_RuntimeKinded` placeholder arms (box-word, `None`-literal, not-provably-int)
  are each paired with `gen._word_mark_runtime_kinded(t)`, the open-coded pairing
  `emit_resolve.py` already uses (part 1's helper has not landed, so no helper was added).
- The read-side marker condition now has the list twin's `'n' in _tkinds` arm, so a
  homogeneous `None`-bearing tuple is marked for unindexed reads.

Quick test: `test_gimple_list_repr_precedence.py` cases (e) and (f) (reference path).
They fail on the pre-fix tree (verified by reverse-applying the patch) and pass now.
`repr((True, 2.5))` is unchanged: it still routes via the first branch.

Not done:
- The done-when test `test_gir_selfhost_worklist_part4_part2.py` (added here) needs a
  self-host build and `SELFHOST_OUT`. Not run. Integrator: build with
  `python3 tools/selfhost_probe.py build <dir>`, then
  `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part4_part2.py`.
  Until it passes, this doc stays; do not delete it on the reference-path test alone.
- Known residue to check at that run: `str(make_pair(3, "x"))` (returned tuple) may still
  differ; per the Notes that is the return-side publish (`gen._return_value_slot_kinds`),
  not this part.

## Status (2026-12-13, planning/scoping round — reference half confirmed, self-host build blocked upstream)

Round on branch `work/a20n17-gir-selfhost-worklist-part4-pa` (claim
`a20n17-gir-selfhost-worklist-part4-pa`). No code changed: the defect this doc owns is
already fixed on the reference path, and the remaining acceptance step is blocked by a
pre-existing self-host build break that belongs to the parked xhard build docs, not to
the tuple arms. Measurements, in the order they were taken:

- Code state (master `4caf70248`): the `2924d6b45` fix is present — all three
  `_lower_tuple_literal` arms in `mojo/backend_gimple/emit_exprs.py` (box-word,
  `None`-literal, not-provably-int) are paired with `gen._word_mark_runtime_kinded(t)`
  on the same `t`, and the read-side marker condition carries the list twin's
  `'n' in _tkinds` arm. The later returned-tuple work (`0dba1670f`, marks through
  `repr`/`str` of a returned `(None,)`) is also present. The 2026-12-13 census in
  `GIR_selfhost_worklist-part4` records zero unpaired `_RuntimeKinded` writers; the
  tuple arms are the only remaining open-coded triples (each already pairs the row
  with `FLAG_SLOT_KINDS` + `FLAG_RUNTIME_KINDED`, i.e. exactly what
  `emit_infra.mark_runtime_kinded_container` writes).
- `python3 test_gimple_list_repr_precedence.py` — PASS (cases (a)–(i), including (e)
  the `(None,)` runtime-kinded mark, (f) routing with the isinstance tag blinded,
  (g) returned `(None,)`, (h) the three `strings/20` call sites).
- `tools/pydiff.py tools/pydiff_corpus/strings/20_tuple_repr.py` under memslot
  (8 GB) — `1 programs: OK 1`: the reference-compiled program matches CPython.
- `python3 tools/dangling_doc_refs.py --ratchet` — clean at base (no file at/above
  baseline), so deleting this doc later needs only the fixes listed below.
- Self-host build ATTEMPTED and FAILED before any probe could run:
  `python3 tools/memslot.py --gb 24 --minutes 240 --label
  a20n17-gir-selfhost-worklist-part4-pa -- python3 tools/selfhost_probe.py build
  <out>`. Generation completed (the whole-closure `fire.ci` was produced and gcc
  ran on it; peak 15.4 GB, so this is not a memory kill), then gcc failed with
  exactly 8 errors, ALL in the generated `Parser._parse_stmt`
  (`fire_compiler.py`, def at line 10614): 4× `error: expected expression before
  '(' token` at the `return self._parse_funcdef([])` sites (lines 10769, 10771),
  `return self._parse_assert()` (10895) and `return self._parse_funcdef(decs)`
  (11032); 4× `error: invalid argument to gimple call` with
  `mojo_box_from_bool (<<< error >>>)` anchored at line 11169 (end of
  `_parse_stmt`). The tree was unmodified for this attempt — the break is
  pre-existing on master and is the same class parked in the xhard self-host docs
  (e.g. `GIR_selfhost_worklist-part10`, `GIR_selfhost_worklist-part2-part4-part2`:
  repeated `selfhost_probe.py build` gcc-stage failures). It is NOT in this doc's
  arms: `_lower_tuple_literal` generates and routes correctly on the reference
  path (above), and the erroring function is the parser, not the repr lowering.

### Plan (exact order; next round executes without re-measuring any of the above)

1. Whoever owns the self-host build break fixes the `_parse_stmt` lowering: repro
   is the build command above, redirecting output to a log file and grepping
   `error:` (the log is ~53 MB, almost all warnings). Suspect loci, from the
   error signature: the lowering of `return self._parse_*()` method-call returns
   and of the bool boxing feeding them inside `Parser._parse_stmt` — compare
   against the neighbouring `return self._parse_pass()`-style sites (lines
   10890–10894) that generate cleanly. This is xhard programme work; do not
   attempt it from this doc.
2. Rebuild once the build is green:
   `python3 tools/memslot.py --gb 24 --minutes 240 --label <claim> -- python3
   tools/selfhost_probe.py build <abs-out>` (24 GB = the suite's measured
   `module` class for `selfhost`; 240 min because the gcc TU exceeds 45 min
   under fleet load — measured by the parked sibling rounds).
3. Run the done-when test: `SELFHOST_OUT=<abs-out> python3
   test_gir_selfhost_worklist_part4_part2.py`. It asserts the probe verdict for
   `20_tuple_repr` is `identical` and that the self-hosted `.ci` contains at
   least 2 `mojo_repr_list_kinds (` calls (the `(None,)` and `(True, 2.5)`
   values). Reference-side cases (g)/(h) already pin the returned-tuple routing,
   so if the probe differs ONLY on `str(make_pair(3, "x"))`, record the
   compiled-only return-side divergence here rather than widening this doc.
4. On a pass: DELETE this doc in the same commit, drop its row from
   `bugs/hard/README.md` (the hand-maintained hard index — the only
   `.md`-spelled citation of this doc; the SPLIT headers in
   `GIR_selfhost_worklist-part4` / `-part1` name the bare stem without `.md` and
   are ratchet-safe historical records), and run
   `python3 tools/dangling_doc_refs.py --ratchet` until clean. Do not regen
   `bugs/OPEN_WORK.md` (the landing stack does).
5. Optional, not acceptance-blocking: route the three tuple triples through
   `emit_infra.mark_runtime_kinded_container` (the one helper part 1 landed).
   Since that path touches `mojo/backend_gimple/`, it owes a byte-identical
   reference `.ci` for `strings/20` before/after (`cmp`) plus
   `python3 tools/suite.py stdlib` exit 0.

Decision needed: none for this doc. The only open question is ownership/timing of
step 1 (the self-host build break), which is the integrator's xhard queue.

## Status (2026-12-14, round a20n298 — fresh gb30 build RED with a NEW failure class; Done-when not run, doc stays)

Round on branch `work/a20n298-gir-selfhost-worklist-part4-pa` (claim
`a20n298-gir-selfhost-worklist-part4-pa`), base `ca8f5f81c`, which has the
breakthrough commit `879acb224` (self-host build green, a20n253) as an ancestor.
No code changed. Fresh build with the prescribed fleet form — memslot gb 30,
minutes 60, `tools/selfhost_probe.py build <abs-out>` — exited 1 (memcap peak
19.5 GB under the 30 GB ceiling, so not a memory kill; the run also waited in
the memslot queue behind other lanes). No `mojo_selfhost` binary was produced,
so the Done-when test could not run and this doc is NOT deleted.

First errors, verbatim (worktree prefix stripped):

- Generation refused one module, twice:
  `# ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' from mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound to a container or pointer value (container value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type; no representation holds both; refused`
  The refused source at `emit_calls.py:13453-13455` is unchanged between
  `879acb224` and `ca8f5f81c` (the only `emit_calls.py` change in that range is
  `2e6305b70`, +8 lines in `_pop_spread_param`), so whether this refusal is new
  or the drop below is order/load dependent is unresolved here.
- gcc then failed with 137 true `error:` diagnostics, first ones:
  - `mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0'`
  - `mojo/backend_gimple/cpp_core.py:7835:10: error: assignment to 'MojoList *' from 'int' makes pointer from integer without a cast`
  - `mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__bare_name_target_names_9f63a2'?`
  - `mojo/middle/methods_shared.py:1153:14: error: conflicting types for 'mojo_middle_resolve_shared__is_none_literal_9f63a2'; have '_Bool(int64_t)'`
  - `mojo/backend_gimple/module_gen.py:26057:96: error: unexpected RHS for assignment before ';' token`

  Classes by file: `module_gen.py` and `emit_stmts.py` dominate (assignment /
  implicit-declaration / conflicting-types), i.e. cross-module functions from
  `emit_exprs`/`emit_methods`/`emit_funcs` are called (or redeclared with a
  different type) but never emitted — the sibling-drop pattern, NOT the
  pre-breakthrough `_parse_stmt` class: zero `_parse_stmt` errors this run.

Reference half re-verified on this tree: `python3
test_gimple_list_repr_precedence.py` — PASS.

Next step (unchanged in shape, updated in locus): whoever owns the self-host
build break repros with the build command above and greps the log for
`error:`; the suspect is now the generation-side drop/refusal cascade above
(starting at the `emit_calls` refusal), not `_parse_stmt` lowering. Once a
from-tree build is green again, run step 3-4 of the 2026-12-13 plan verbatim
(Done-when test under `SELFHOST_OUT`, then delete this doc + README row +
citation repairs + ratchet zero-NEW).

## Status (2026-12-14, lane a20n338-gir-selfhost-worklist-part4-pa, round 3): reference halves fresh-green, no gb30 (fleet green still unreported, a20n320 in flight), doc stays

Branch `work/a20n338-gir-selfhost-worklist-part4-pa` at base `38cab2a46`.
No code changed in this lane; the only edit is this Status. The landed
reference half is unchanged and present: all three `_lower_tuple_literal`
arms in `emit_exprs.py` pair their `_RuntimeKinded` placeholder with
`gen._word_mark_runtime_kinded(t)` on the same `t` (lines 14072, 14083,
14100), and the read-side marker condition carries the list twin's
`'n' in _tkinds` arm (line 14203). The earlier green-baseline build fix
`0df15425b` is an ancestor of this base (named by hash only; that
deleted doc's path is not cited here).

Regression check first, per scope: the regressed-build doc's latest
Status (a20n304 round 1) records the scan fix `b4c7e0669` landed on
master via `237042a19` (verified an ancestor of this base), the
per-module `full_arg_pairs` refusal gone, pin/neighbours/`stdlib-syntax`
green — but the fleet gb30 confirmation still pending, the doc not
deleted, and no fleet green reported. The sibling confirmation lane
a20n320's branch sits at that same land commit `237042a19` with no
confirming commit yet, so its gb30 build is still in flight on this
base lineage. Per scope the gb30 build is therefore NOT run this
round (it runs only once the regression doc reports fleet green on
master; running it now would duplicate the sibling lane's in-flight
same-base build). No probe verdict is claimed.

For the record, the still-unconfirmed regression's first diagnostic
verbatim (lane a20n296 measurement at base `828400795`, as filed in
that doc; not re-measured here because no build was run):

```
# ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' from mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound to a container or pointer value (container value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type; no representation holds both; refused
mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]
```

Reference halves re-measured fresh on this tree today, unchanged:

- `python3 test_gimple_list_repr_precedence.py`: PASS, exit 0
  (`PASS: list repr precedence`; cases (a)–(i) including (e) the
  `(None,)` runtime-kinded mark and (f) routing with the isinstance
  tag blinded).
- `python3 tools/pydiff.py tools/pydiff_corpus/strings/20_tuple_repr.py`
  under an 8 GB memslot: `1 programs: OK 1`, exit 0, peak 0.2 GB —
  the reference-compiled program matches CPython on `repr((None,))`,
  `repr((True, 2.5))`, `repr((1, (2,), [3]))` and
  `str(make_pair(3, "x"))` in that corpus file.
- `python3 test_gir_selfhost_worklist_part4_part2.py` with
  `SELFHOST_OUT` unset still FAILs naming `SELFHOST_OUT`, exit 1, as
  designed (2 failures, both on the unset-variable assertion).

Next step, unchanged and still exactly one build + probe once the
upstream self-host build is reported fleet green again (fix owned
outside this doc): rebuild with the fleet gb30 form
(`python3 tools/memslot.py --gb 30 --minutes 60 -- python3 tools/selfhost_probe.py build <abs-out>`,
no nested `memcap.py` wrapper), then
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part4_part2.py`
requiring `identical` for `20_tuple_repr` and at least 2
`mojo_repr_list_kinds (` calls in its probe `.ci` (the `(None,)` and
`(True, 2.5)` values). Only on that observed verdict: delete this
doc in the same commit, drop its row from the hard index, repair
citations, and run `python3 tools/dangling_doc_refs.py --ratchet`
to zero NEW citations.

No behaviour was changed in this lane (the tuple-literal pairing landed
earlier); this entry records the fresh reference verdicts and why no
gb30 build was run. No compiled-path code was touched, so no
stdlib/test_gimple run is owed.
