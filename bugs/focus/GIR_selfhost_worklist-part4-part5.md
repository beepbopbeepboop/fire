SPLIT: GIR_selfhost_worklist-part4-part5-part1

# GIR self-host worklist part 4, part 5: integration — all three corpus programs identical and the tag-loss sites on record

Split from `GIR_selfhost_worklist-part4` (hard). This is the closer part: it lands the
hard doc's own Done-when test over all three affected programs and writes down where the
`_RuntimeKinded` tag is set in the reference and where it was dropped in the compiled
path. It assumes parts 1–4 (the list-literal `_RuntimeKinded` tag fix for
`strings/17`, the tuple-literal twin for `strings/20`, the `b`/`n` slot-kind part
for `strings/19`, and the remaining writers/readers audit) have landed;
if one has not, this part reports exactly which program/shape still differs instead of
re-fixing it.

## Goal

Prove, in one place, that the self-hosted compiler selects `mojo_repr_list_kinds` for a
container whose element kinds include `None` or `bool`, so `strings/17`, `strings/19`
and `strings/20` print what CPython prints — and record the tag-loss sites (file and
function) in the hard doc.

## Acceptance

- `strings/17`, `strings/19` and `strings/20` are all `identical` under
  `tools/selfhost_probe.py probe <SELFHOST_OUT>` (self-hosted `.ci` == reference `.ci`
  for each, exit 0).
- The generated `.ci` for a list holding `None`/`bool` calls `mojo_repr_list_kinds`, not
  `_mojo_repr_list` (asserted from the probe output for all three programs, the hard
  doc's second bullet).
- `bugs/focus/GIR_selfhost_worklist-part4.md` carries a dated Status entry recording the
  tag-loss sites: where `_RuntimeKinded` is set in the reference (per producer site
  fixed by parts 1, 2 and 4) and where it was dropped compiled (the sentinel lowering
  read by `emit_infra.py::_list_repr_fn`'s `isinstance` branch, and any `b`/`n` byte
  detection fixed by part 3) — file and function for each. The hard doc itself stays;
  deleting it is the owner's once every part is closed.
- The hard doc's pinned tests still pass:
  `python3 test_ptr_registry.py --group kinds_table`,
  `python3 test_mixed_kind_name_representation.py`,
  `python3 test_rowless_list_repr.py`, `python3 test_gimple_list_repr_precedence.py`.

## Done when

New test `test_gir_selfhost_worklist_part4.py` (added by this part — the name the hard
doc's Done-when section specifies). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/strings/17_str_repr_bool_none.py tools/pydiff_corpus/strings/19_repr_containers.py tools/pydiff_corpus/strings/20_tuple_repr.py`
and asserts all three verdicts are `identical`/`OK` (probe exit 0). Run:
`SELFHOST_OUT=<built self-host dir> python3 test_gir_selfhost_worklist_part4.py`.
It fails (not skips) when `SELFHOST_OUT` is unset.

## Notes

- This part adds no codegen change of its own unless the probe reveals a residual shape
  the four fix parts missed — then file it back onto the owning part's doc (one doc per
  bug) rather than patching here under a fifth heading.
- Keep to the one tag-loss class: do not add a second repr dispatch path beside the
  existing one (the hard doc's standing instruction).

## Status (2026-12-11, replan)

Replanned into `GIR_selfhost_worklist-part4-part5-part1`. The rest of this doc is owned elsewhere: the three-program fix is in the part4 fix docs (the list-literal tag fix for `strings/17`, the tuple tag fix for `strings/20`, and the `b`/`n` slot-kind fix for `strings/19`), and the Done-when test `test_gir_selfhost_worklist_part4.py` already exists. Its built-binary run is the integrator's `tools/selfhost_probe.py build` and `probe`, not a fast-tier test, so no part of it is filed here.

## Status (2026-12-13, planning round — lane `a20n12-gir-selfhost-worklist-part4-pa`)

Verdict this round: **planning** (the remaining acceptance is the integrator's
self-host build+probe, a >1h programme over this lane's 8 GB memslot budget, not a
1h fix). No codegen change was made here: per the Notes, a residual shape belongs
on its owning part's doc, not patched under this fifth heading. The doc stays
open solely for the built-binary run below. Branch
`work/a20n12-gir-selfhost-worklist-part4-pa`; this section lands in the commit
that carries it.

Landed this round (Acceptance bullet 3, in substance): the tag-loss census in
`bugs/focus/GIR_selfhost_worklist-part4.md` is refreshed to master `310193c80` —
zero unpaired `_RuntimeKinded` writers (4 constructor sites: the
`emit_infra.mark_runtime_kinded_container` helper body plus the three paired
open-coded triples in `emit_exprs._lower_tuple_literal`; 17 helper calls
elsewhere), the sentinel-drop reader (`emit_infra._list_repr_fn`), and the
current `b`/`n` detection state (one `is_none_literal_expr` predicate in
`mojo/middle/exprtypes.py`, landed `d6c9a9042`; the raw-name `_bool_valued`
spots were fixed by `7477c2c07` and are pinned under the compiled-path model
by `test_gir_slot_kind_compiled_model.py` — the five-shape verdict on a
from-tree binary is still pending in
`GIR_selfhost_worklist-part4-part3-part3-part3`).

Measured this round (clean master `310193c80`, before any edit; this round's
diff is docs only, so no code result below can be an artefact of it):

- Buildless reference routing (part5-part1's landed half): case (i)
  `test_corpus_none_bool_containers_route_to_kinds` in
  `test_gimple_list_repr_precedence.py` — PASS (`8dd4fdad5` on master,
  ancestry verified by `git merge-base --is-ancestor` for `8dd4fdad5`,
  `2924d6b45`, `d6c9a9042`, `8c3188e35`, `5b145633b`).
- Pinned tests named in this doc's Acceptance: `test_gimple_list_repr_precedence.py`
  PASS; `test_rowless_list_repr.py` PASS; `test_ptr_registry.py --group kinds_table`
  PASS (4 passed — the stale `sizeof(MojoList)` tripwire noted in parked sibling
  docs does not fire on this HEAD); `test_mixed_kind_name_representation.py` —
  admission queued in `tools/memslot.py` (`--gb 8`) at time of writing and not
  completed in this lane, so it is NOT counted as a pass here (parked sibling
  docs measured it passing its early cases on clean master under less load,
  with 60 s case timeouts under load; re-run it with the probe below).
- Writer/reader pins: `test_gir_selfhost_worklist_part4_part1.py --pins` 3/3 PASS;
  `test_gir_selfhost_worklist_part4_part4.py` all passed;
  `test_gir_selfhost_worklist_part4_part3_part2.py` PASS (`ipnb`/`n`/`bb`/`ii`).
  Known pre-existing, not this round: `test_gir_selfhost_worklist_part4_part3_part1.py`
  prints two identity FAILs on clean master (the `_is_none_literal` wrappers are
  real delegating defs by design, not aliases).
- Done-when test as designed: `env -u SELFHOST_OUT python3
  test_gir_selfhost_worklist_part4.py` FAILS (exit 1, "SELFHOST_OUT is unset") —
  it cannot pass by accident and has not been run against a built binary.

Exact remaining plan (integrator, in order):

1. Build once, one build at a time, absolute out dir, log to a file:
   `python3 tools/memslot.py --gb 30 --minutes 240 --label <label> --
   python3 tools/selfhost_probe.py build /ABS/OUT`
   (nominal ~15 min/~10 GB under memcap 30 per `tools/selfhost_probe.py`;
   parked sibling lanes measured multi-hour memslot queues under contention —
   the queue is the blocker, not code. Do not reuse a sibling lane's binary
   as evidence: provenance is another tree, and at least one sibling binary
   on this machine was measured unable to read its input.)
2. `SELFHOST_OUT=/ABS/OUT python3 test_gir_selfhost_worklist_part4.py` —
   asserts strings/17, 19, 20 all `identical` and a `mojo_repr_list_kinds (`
   call in each self-hosted `.ci` wherever the reference `.ci` has one. Also
   run, against the same binary, `test_gir_selfhost_worklist_part4_part1.py`,
   `..._part2.py`, `..._part3.py`, and the queued
   `test_mixed_kind_name_representation.py`.
3. Decision branches if a shape differs (fix on the owning part's doc, not here):
   strings/17 list tag → part1 (`emit_exprs._lower_list_literal` /
   `_append_container_word_element` → `mark_runtime_kinded_container`);
   strings/20 tuple tag/read-side → part2 (`emit_exprs._lower_tuple_literal`
   triples + `'n' in _tkinds` marker; returned-tuple residue →
   `gen._return_value_slot_kinds`, recorded on part2);
   strings/19 `set_kinds` bytes (`n`/`ipnb` vs `i`) → part3-part3
   (`is_none_literal_expr` / `is_python_bool_expr` detection in
   `mojo/middle/exprtypes.py`, `_list_literal_slot_kind` in `emit_exprs.py`;
   do not touch `_LITERAL_SLOT_KIND_LONG` / `_STRUCT_KIND_BYTE` unless the
   runtime row alone cannot carry a shape).
4. If (2) passes in full: delete THIS doc in the same commit, fix the two
   citations of it (`bugs/focus/GIR_selfhost_worklist-part4.md` SPLIT line and
   `bugs/hard/README.md`) to name the bug/commit instead of the path, and run
   `python3 tools/dangling_doc_refs.py --ratchet` until zero NEW citations
   (the 14 `bugs/xhard/` park-drift files pre-exist and are not to be
   re-baselined here). The hard doc itself stays — deleting it is the owner's
   once every part is closed.

Blockers: the self-host build's memslot queue and ~30 GB reservation under
sibling-lane contention (item 1); no code blocker is known on the reference
path. This doc must not be deleted on the reference-path results above alone.

## Status (2026-12-14, lane `a20n259-gir-selfhost-worklist-part4-pa` — reference half re-run fresh; gb30 build attempt launched, verdict in follow-up commit)

Verdict so far: **partial**. This commit lands the fresh reference half plus a
census refresh only — no codegen change, because the census and every pinned
reference test below are green, so no owed pin/fix on the reference path was
found, and per the Notes a residual shape belongs on its owning part's doc.
The Done-when remains the built-binary probe, which this doc's own terms
forbid closing on reference results alone; the doc therefore stays open.
Branch `work/a20n259-gir-selfhost-worklist-part4-pa`, base `219e404a4`.

Census refreshed at `219e404a4` (AST walk of `mojo/backend_gimple/*.py`):
still exactly 4 `_RuntimeKinded(` constructor sites — the
`mark_runtime_kinded_container` helper body (`emit_infra.py:9554`, class at
`:9533`) and the three paired open-coded triples in
`emit_exprs._lower_tuple_literal` (`emit_exprs.py:14063/14074/14091`) — and
still 17 `mark_runtime_kinded_container` calls elsewhere; zero unpaired
writers, pinned by `test_gir_selfhost_worklist_part4_part4.py` (PASS below).
Reader anchors drifted since the 2026-12-13 census: `_list_repr_fn` is now
`emit_infra.py:9350`, `_STRUCT_KIND_BYTE` (`emit_infra.py:9496`) still has
`'none': 'n'` and no `bool`, `_LITERAL_SLOT_KIND_LONG`
(`emit_exprs.py:13550`) still has no `b`/`n` entries,
`_list_literal_slot_kind` is `emit_exprs.py:13228`, and the one
`is_none_literal_expr` predicate is `mojo/middle/exprtypes.py:1013`
(`is_python_bool_expr` at `:1026`). Ancestry re-verified with
`git merge-base --is-ancestor`: `8dd4fdad5`, `d6c9a9042`, `c07ef39f6` (the
CODEGEN build round-4 partial fix) are all ancestors of `219e404a4` — the
reference fixes this part integrates are upstream, not re-landed here.

Measured fresh this round at `219e404a4`:

- Pinned tests named in this doc's Acceptance: `test_gimple_list_repr_precedence.py`
  PASS; `test_rowless_list_repr.py` PASS; `test_ptr_registry.py --group
  kinds_table` PASS (4 passed); `test_mixed_kind_name_representation.py` PASS
  (all 20 cases — the test the 2026-12-13 round could not complete was
  queued in memslot, not failing).
- Writer/reader pins: `test_gir_selfhost_worklist_part4_part1.py --pins` PASS
  (3/3); `test_gir_selfhost_worklist_part4_part4.py` all PASS (including
  `test_every_runtime_kinded_writer_is_paired`);
  `test_gir_selfhost_worklist_part4_part3_part2.py` PASS (`ipnb`/`n`/`bb`/`ii`);
  `test_gir_selfhost_worklist_part4_part3_part1.py` PASS (the corrected
  agreement pin from the a20n42 round — the two identity FAILs recorded on
  2026-12-13 no longer occur).
- Reference vs CPython: `tools/pydiff.py` over strings/17, 19, 20 under
  `tools/memslot.py --gb 8` — `3 programs: OK 3`, peak 0.6 GB, exit 0.
- Done-when test as designed: `env -u SELFHOST_OUT python3
  test_gir_selfhost_worklist_part4.py` FAILS (exit 1, "SELFHOST_OUT is
  unset") — it cannot pass by accident and has not been run against a built
  binary.

Build attempt: one gb30 memslot attempt (`tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`) was
launched this round from this tree; its verbatim first gcc errors (expected
still gcc-red per (the deleted CODEGEN self-host gcc-failures bug doc; fixed in 0df15425b) round 4:
the `ClosureLoader.gen` field/param typing, the `myinterpreter.py`
`(void *)` double-conversion lines, and the link-inline cpp
`__mgco_contextlib__run_word_Awaiter` declaration) are recorded in the
follow-up Status entry/commit on this branch. No sibling/CAS binary is
counted as evidence either way. If the attempt unexpectedly produces
`mojo_selfhost`, the next step is plan step 2 of the entry above against
that binary; the doc is deleted only on a full `identical` pass there.

## Status (2026-12-14, lane `a20n259-gir-selfhost-worklist-part4-pa` — gb30 build attempt verdict: still gcc-red, no binary, doc stays open)

The one mandated build attempt ran from this tree at base `219e404a4` (plus
the docs-only commit above): `tools/memslot.py --gb 30 --minutes 240 --
python3 tools/selfhost_probe.py build <abs-out>` — `build failed`, child
exit 1, peak 18.7 GB under the 30 GB ceiling, and no `mojo_selfhost` was
produced (out dir empty), so the Done-when probe was NOT run. No
sibling/CAS binary was substituted. Verdict: **partial** (reference half
green fresh, binary half blocked on (the deleted CODEGEN self-host gcc-failures bug doc; fixed in 0df15425b));
this doc is not deleted.

First gcc errors verbatim (absolute worktree prefix stripped):

- `mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]`
- `mojo/backend_gimple/cpp_core.py:7835:10: error: assignment to 'MojoList *' from 'int' makes pointer from integer without a cast [-Wint-conversion]`
- `mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__bare_name_target_names_9f63a2'? [-Wimplicit-function-declaration]`
- `mojo/backend_gimple/emit_resolve.py:4418:8: error: assignment to 'MojoSet *' from 'int' makes pointer from integer without a cast [-Wint-conversion]`

Whole-log count: 136 gcc error lines at 98 distinct file:line loci, by file
`module_gen.py` 61, `emit_stmts.py` 44, `methods_shared.py` 10,
`emit_methods.py` 7, `emit_resolve.py` 5, `emit_funcs.py` 5, `cpp_core.py` 2,
`funcs_shared.py` 2. The dominant family in this run is NEW against the
round-4 enumeration in the CODEGEN doc: implicit declarations (later
"conflicting types" at their definitions) for cross-module `emit_funcs_*`
functions called from `cpp_core`/`emit_resolve`/`emit_stmts`/`module_gen`/
`methods_shared` — a prototype/ordering defect in the single-TU closure,
owned by the CODEGEN doc, not patched here (per this doc's Notes a residual
belongs on its owning doc; the `_is_none_literal` implicit declaration at
`emit_resolve.py:4893` in the same family is likewise CODEGEN's to sequence).
Of round 4's loci, the `ClosureLoader.gen` pair is present verbatim —
`mojo/middle/funcs_shared.py:4050:1: error: non-trivial conversion in 'var_decl'`
and `:4066:1: error: non-trivial conversion in 'component_ref'` — while the
`myinterpreter.py` double-conversion lines, the `_f8_*` family, the 5696
locus and the link-inline cpp awaiter line do not appear in this run's error
set (gcc may have stopped before those TUs/loci; not inferred further).

Exact remaining plan is unchanged from the 2026-12-13 entry above, with the
CODEGEN doc's next-round order now headed by this run's implicit-declaration
family: (1) CODEGEN doc lands a from-tree build producing `mojo_selfhost`;
(2) build once under gb30, then `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` plus the part1/part2/part3 done-when
tests and `test_mixed_kind_name_representation.py` against that binary;
(3) only on a full `identical` pass, delete this doc in the same commit, fix
its citations, and ratchet to zero NEW. This doc must not be deleted on the
reference-path results above alone.

## Status (2026-12-14, lane `a20n387-gir-selfhost-worklist-part4-pa` — reference half re-run fresh green; gb30 build TIMEOUT at the 60-min fleet cap, doc stays open)

Verdict: **partial**. This commit lands the fresh reference half plus this
build verdict only — no codegen change, so no compiled-path re-verification
was owed. The Done-when (`test_gir_selfhost_worklist_part4.py` against a
binary built from this tree, all three programs `identical`) was NOT met:
the build attempt timed out in generation and produced no binary, so the
probe was not run and this doc is NOT deleted (this doc's own terms forbid
closing on reference results alone). Branch
`work/a20n387-gir-selfhost-worklist-part4-pa`, base `770a36dbc`. Ancestry
re-verified with `git merge-base --is-ancestor`: `3169f082c` (the fleet
self-host build green close) and `0df15425b` are both ancestors of
`770a36dbc`; no sibling/CAS binary was used as evidence.

Measured fresh this round at `770a36dbc` (tree clean before and after):

- Pinned tests named in this doc's Acceptance, all PASS:
  `test_ptr_registry.py --group kinds_table` (4 passed);
  `test_rowless_list_repr.py` PASS; `test_gimple_list_repr_precedence.py`
  PASS; `test_mixed_kind_name_representation.py` PASS (all 20 cases).
- Done-when test as designed: `env -u SELFHOST_OUT python3
  test_gir_selfhost_worklist_part4.py` FAILS (exit 1, "SELFHOST_OUT is
  unset") — it cannot pass by accident and has not been run against a
  built binary.

Build attempt: one attempt from this tree, fleet form
(`tools/memslot.py --gb 30 --minutes 60 -- python3
tools/selfhost_probe.py build <abs-out>`; `python3` is 3.15.2 here).
Verdict: `memcap: TIMEOUT  ran 60.0 min > 60.0 min time limit`, peak
7.4 GB under the 30 GB ceiling, child exit 124, out dir empty — no
`mojo_selfhost` was produced and generation never reached the main
compile/link. The machine carried load average ~13 (18 cores) with a
concurrent sibling gb30 build throughout; a cold fresh-worktree
generation did not finish inside the 60-min fleet cap under that load.
No sibling/CAS binary was substituted.

First errors verbatim (absolute path prefixes stripped; non-fatal
fallbacks generation continued past — 13 link-mode cpp unit failures and
106 gcc error lines in the whole log, plus 2417 `# ERROR: compiling
imported module` lines over 108 distinct modules in 2734 log lines):

- `# ERROR: compiling imported module 'types' from types.py: cannot compile module: frame attribute \`f_locals\` is not modelled on the compiled path (CODEGEN_frame_f_locals_and_settrace)`
- `link_inline_module.cpp:200:87: error: request for member 'get' in 'mojo_class_getattr(2192268, ((char*)((const char*)"_value2member_map_")))', which is of non-class type 'int64_t' {aka 'long long int'}`
- `link_inline_module.cpp:237:26: error: cast from 'Popen*' to 'int' loses precision [-fpermissive]`

The kill cause is the wall clock, not these lines: memcap's own verdict
records it as a TIME failure, not a verdict on the code. Exact remaining
plan is unchanged from the 2026-12-13 entry above (build once from this
tree when the queue admits a sole build, then the Done-when probe over
strings/17, 19, 20 requiring `identical`, then delete this doc in the
same commit with citations fixed and the ratchet at zero NEW only on a
full pass). This doc must not be deleted on the reference-path results
above alone.

## Status (2026-12-14, lane `a20n393-gir-selfhost-worklist-part4-pa` — reference half re-run fresh green; sole gb30 build TIMEOUT at the full 240-min budget, doc stays open)

Verdict: **partial**. This commit lands the fresh reference half plus this
build verdict only — no codegen change, so no compiled-path re-verification
was owed. The Done-when (the part4 test against a binary built from this
tree, all three programs `identical`) was NOT met: the build timed out
at its full 240-min budget and produced no binary, so the probe was not
run and this doc is NOT deleted (this doc's own terms forbid closing on
reference results alone). Branch
`work/a20n393-gir-selfhost-worklist-part4-pa`, base `e25e00697`.
Ancestry re-verified with `git merge-base --is-ancestor`: `3169f082c`
(the fleet self-host build green close) is an ancestor of `e25e00697`;
no sibling/CAS binary was used as evidence.

Measured fresh this round at `e25e00697` (tree clean before and after):

- Pinned tests named in this doc's Acceptance, all PASS:
  the kinds_table group (4 passed); the rowless list repr test PASS;
  the list-repr precedence test PASS; the mixed-kind test PASS
  (all 20 cases, under a gb8 memslot, peak 0.2 GB).
- Done-when test as designed: with `SELFHOST_OUT` unset it FAILS
  (exit 1, "SELFHOST_OUT is unset") — it cannot pass by accident and
  has not been run against a built binary.
- Dangling-citation ratchet before any edit: exit 0, no file gained a
  citation.

Build attempt: one attempt from this tree, fleet form
(`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; `python3` is 3.15.2 here).
Verdict: `memcap: TIMEOUT  ran 240.0 min > 240.0 min time limit`,
peak 13.4 GB under the 30 GB ceiling, child exit 124, out dir empty
(no `mojo_selfhost` produced; cleaned up after). At the kill the log
tail was still `# ERROR: compiling imported module` lines — generation
never finished, and never reached a completed main compile/link. The
machine carried load averages ~9-13 (18 cores) throughout, with
concurrent sibling lanes; a cold fresh-worktree generation did not
finish inside even the 240-min budget under that load. This is the
second consecutive fleet timeout on this doc (60 min, then 240 min),
at a higher peak (13.4 GB vs 7.4 GB) — progress in admission/runtime,
not yet in completion. No sibling/CAS binary was substituted, and no
retry build was launched this round.

First errors verbatim (absolute path prefixes stripped; non-fatal
fallbacks generation continued past — 13070 `# ERROR: compiling
imported module` lines over 118 distinct modules, 334 gcc error
lines (52 of them in `link_inline_module.cpp`) in the whole log of
13388 lines):

- `# ERROR: compiling imported module 'types' from types.py: cannot compile module: frame attribute \`f_locals\` is not modelled on the compiled path (CODEGEN_frame_f_locals_and_settrace)`
- `link_inline_module.cpp:200:87: error: request for member 'get' in 'mojo_class_getattr(2192268, ((char*)((const char*)"_value2member_map_")))', which is of non-class type 'int64_t' {aka 'long long int'}`
- `link_inline_module.cpp:237:26: error: cast from 'Popen*' to 'int' loses precision [-fpermissive]`

The kill cause is the wall clock, not these lines: memcap's own verdict
records it as a TIME failure, not a verdict on the code. Exact remaining
plan is unchanged from the 2026-12-13 entry above (build once from this
tree when the queue admits a sole build that can finish generation,
then the Done-when probe over strings/17, 19, 20 requiring `identical`,
then delete this doc in the same commit with citations fixed and the
ratchet at zero NEW only on a full pass). This doc must not be deleted
on the reference-path results above alone.
