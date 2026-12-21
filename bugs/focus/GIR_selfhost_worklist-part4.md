SPLIT: GIR_selfhost_worklist-part4-part4

# GIR self-host worklist part 4: repr of containers holding None/bool uses the generic path

Split from `GIR_selfhost_worklist` (hard). Containers that hold `None` or `bool` are repr'd with the
generic `_mojo_repr_list` instead of `mojo_repr_list_kinds`. The `_RuntimeKinded` list-subclass tag
is lost in the compiled path, so the kind-aware repr is never selected.

Affected corpus programs: `strings/17_str_repr_bool_none.py`, `strings/19_repr_containers.py`,
`strings/20_tuple_repr.py`.

## Goal

Make the self-hosted compiler select `mojo_repr_list_kinds` for a container whose element kinds
include `None` or `bool`, so these three programs print what CPython prints.

## Acceptance

- `strings/17`, `strings/19` and `strings/20` are OK under the self-hosted binary.
- The generated `.ci` for a list holding `None`/`bool` calls `mojo_repr_list_kinds`, not `_mojo_repr_list`.
- The doc records where the `_RuntimeKinded` tag is set in the reference and where it is dropped
  in the compiled path (file and function).

## Done when

New test `test_gir_selfhost_worklist_part4.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/strings/17_str_repr_bool_none.py
tools/pydiff_corpus/strings/19_repr_containers.py tools/pydiff_corpus/strings/20_tuple_repr.py`
and asserts all three verdicts are OK. It fails when `SELFHOST_OUT` is unset.

## Notes

- Existing pinned tests cover the kinds table (`test_ptr_registry.py --group kinds_table`,
  `test_mixed_kind_name_representation.py`, `test_rowless_list_repr.py`). Read them first; the
  gap is the tag, not the table.
- Keep to the one tag-loss site. Do not add a second repr dispatch path beside the existing one.

## Status (2026-12-10, part5 integration)

Parts 1–4 have NOT landed on this branch (their docs `bugs/GIR_selfhost_worklist-part4-part{1,2,3,4}.md`
are all still open), so the three-program acceptance is not yet met. Part 5 landed the Done-when
test `test_gir_selfhost_worklist_part4.py` (fails when `SELFHOST_OUT` is unset; probes
strings/17, 19, 20 and asserts `identical`, plus `mojo_repr_list_kinds (` in the self-hosted `.ci`
wherever the reference `.ci` has it). It has not been run against a built binary here: that needs
`tools/selfhost_probe.py build`, which is the integrator's job.

## Status (2026-12-11, part5 re-check against master)

- Part 4 (remaining writers/readers audit) is LANDED on master as `5b145633b`; its doc is deleted.
  The census above is now current: 7 unpaired writers remain, all in the literal lowerings owned by
  parts 1–2 (`_lower_list_literal`, `_append_container_word_element`, `_lower_tuple_literal`).
- Parts 1, 2 and 3 are still OPEN on master (`bugs/GIR_selfhost_worklist-part4-part{1,2,3}.md`), so
  the three-program acceptance is not yet met. Part 5's Done-when test
  `test_gir_selfhost_worklist_part4.py` fails (not skips) with `SELFHOST_OUT` unset (run 2026-12-11).
  Against a built binary it still needs `tools/selfhost_probe.py build` — the integrator's job.

### Tag-loss sites (recorded, file and function)

Where `_RuntimeKinded` is SET in the reference (the placeholder `_struct_slot_kinds[t] = _RuntimeKinded([...])`):
- `mojo/backend_gimple/emit_exprs.py::_lower_list_literal` — box-word arm and not-provably-int arm
  (part 1); the shared `_append_container_word_element` (part 1, list and tuple).
- `mojo/backend_gimple/emit_exprs.py::_lower_tuple_literal` — box-word, `None`-literal and
  not-provably-int arms (part 2).
- `mojo/backend_gimple/emit_resolve.py` — the only two sites that pair the placeholder with
  `gen._word_mark_runtime_kinded(res)` (lines ~6424, ~6436): the precedent.
- Non-literal writers (part 4, landed on master as 5b145633b): every one is now paired with
  `gen._word_mark_runtime_kinded` on the same name, so none is listed here as a tag loss. Their
  sites, for the record: `emit_calls.py` `_lower_call`, `_build_per_element_list`, `_lower_named_call`,
  `_slice_slot_kinds`; `emit_exprs.py` `_lower_binary_tail`; `emit_infra.py` `_reset_func`,
  `_generator_to_list`; `emit_methods.py` `_lower_list_method`; `emit_resolve.py` `_gen_compr_append`.
- Writers STILL UNPAIRED on master (2026-12-11 census over `master`'s `mojo/backend_gimple/`, 21
  `_RuntimeKinded(` writers, 7 unpaired; all are the literal lowerings that parts 1–2 own):
  - `emit_exprs.py`: `_lower_list_literal` (box-word arm ~11713, not-provably-int arm ~11729);
    `_append_container_word_element` (~12282, the shared list/tuple helper, part 1).
  - `emit_exprs.py`: `_lower_tuple_literal` (box-word arm ~13057, `None`-literal arm ~13067,
    not-provably-int arm ~13083, part 2).
  The `class _RuntimeKinded(list)` definition is `emit_infra.py` ~9066; `emit_methods.py:653` and
  `:5643` are comments/docstrings that mention it, not writers.
  Line numbers are as of master 522eb2eed; the function names are the stable anchors.

Where it is DROPPED compiled:
- `mojo/backend_gimple/emit_infra.py::_list_repr_fn` — its `isinstance(gen._struct_slot_kinds.get(rav),
  _RuntimeKinded)` branch is the only route to `mojo_repr_list_kinds` for a container whose
  `_elem_stored` is None. The compiled `_RuntimeKinded([...])` lowers to a sentinel 0 (comment in
  `_list_repr_fn`), so the `isinstance` is False and the value falls through to `_mojo_repr_list`.
  The surviving bit is `FLAG_RUNTIME_KINDED` in `mojo/middle/valueinfo.py`, which the reference
  consults via `gen._word_is_runtime_kinded` and which the still-unpaired literal writers above
  never set (parts 1–2 close this for the literal shapes).
- `mojo/backend_gimple/emit_infra.py::fold_kinds_may_mix` and `_struct_slot_kind_bytes` — readers that
  used to `isinstance`-check the tag alone. Master's part-4 commit made both ask the flag first; no
  further reader change is owed by parts 1–3.

`b`/`n` byte detection (part 3, not a tag problem):
- `mojo/backend_gimple/emit_exprs.py::_is_none_literal` (`isinstance(e, NoneLiteral)`) and
  `mojo/middle/exprtypes.py::is_python_bool_expr` drive `_list_literal_slot_kind` / `_literal_slot_kinds`.
  Note: a second `_is_none_literal` exists in `mojo/middle/resolve_shared.py`; the two should be
  consolidated when part 3 lands (CLAUDE.md: no parallel implementations).
- `_LITERAL_SLOT_KIND_LONG` (`emit_exprs.py`) and `_STRUCT_KIND_BYTE` (`emit_infra.py`) carry no
  `b`/`n` entries.

Line numbers in the part docs have drifted (e.g. `_list_repr_fn` is now near 8885, not 8954); the
function names above are the stable anchors.

## Status (2026-12-13, part5 census refresh — supersedes the 2026-12-11 census above)

Re-measured on master `310193c80` by an AST walk of `mojo/backend_gimple/*.py` for
`_RuntimeKinded(` constructor calls assigned to `_struct_slot_kinds`, crossed with every
`mark_runtime_kinded_container(gen, NAME)` call. The 2026-12-11 census ("21 writers, 7
unpaired") is stale: **zero writers are unpaired now.** There are only four constructor
sites left in the whole backend:

- `mojo/backend_gimple/emit_infra.py::mark_runtime_kinded_container` — the helper's own
  body (the `class _RuntimeKinded(list)` definition is beside it, ~9354 as of this
  commit). This is the ONE writer of the tag in the reference: it sets the
  `_struct_slot_kinds` row and both WordFacts marks (`FLAG_SLOT_KINDS`,
  `FLAG_RUNTIME_KINDED`) on the same value.
- `mojo/backend_gimple/emit_exprs.py::_lower_tuple_literal` — three open-coded triples
  (box-word arm, `None`-literal arm, not-provably-int arm), each immediately followed in
  the same block by `gen._word_mark_slot_kinds(t)` and
  `gen._word_mark_runtime_kinded(t)` on the same `t` (landed as `2924d6b45`). These are
  paired, not helper-routed; they are the only open-coded triples left.

Every other producer routes through the helper (17 calls, function anchors): `emit_exprs.py`
`_lower_list_literal` (two arms), `_append_container_word_element` (shared list/tuple
helper), `_concat_result_kinds`, `_lower_binary_tail`; `emit_calls.py` `_lower_call` (two),
`_build_per_element_list`, `_lower_named_call`, `_slice_slot_kinds` (three);
`emit_infra.py` `_reset_func`, `_generator_to_list`; `emit_methods.py` `_lower_list_method`;
`emit_resolve.py` `_gen_compr_append` (two).

Where the tag is DROPPED compiled (unchanged mechanism, restated with current anchors):
`emit_infra.py::_list_repr_fn` (~9169) routes to `mojo_repr_list_kinds` when
`gen._word_is_runtime_kinded(rav)` or when `_struct_slot_kinds[rav]` is a `_RuntimeKinded`.
The compiled compiler lowers `_RuntimeKinded([...])` to a sentinel 0, so the `isinstance`
answers False there and only the `FLAG_RUNTIME_KINDED` mark survives — which is why every
writer above must pair the row with the flag. `fold_kinds_may_mix` and
`_struct_slot_kind_bytes` (same file) ask the flag first. Pinned buildlessly by
`test_gir_selfhost_worklist_part4_part4.py` (writer audit + sentinel-reader contract) and
`test_gir_selfhost_worklist_part4_part1.py --pins` (helper + list-side writers).

`b`/`n` byte detection, current state: the one literal-`None` predicate is
`is_none_literal_expr` in `mojo/middle/exprtypes.py` (~1013, landed `d6c9a9042`);
`emit_exprs.py` (~53) and `mojo/middle/resolve_shared.py` (~48) keep `_is_none_literal`
names as real delegating defs (a renamed import becomes a weak stub in the compiled
compiler). `_list_literal_slot_kind` (`emit_exprs.py` ~12999) answers `'n'` from that
predicate, then `'b'` via `is_python_bool_expr`. `_LITERAL_SLOT_KIND_LONG`
(`emit_exprs.py` ~13321) still has no `b`/`n` entries; `_STRUCT_KIND_BYTE`
(`emit_infra.py` ~9317) now has `'none': 'n'` but still no `bool`. Reference strings are
pinned (`ipnb`/`n`/`bb`/`ii`) by `test_gir_selfhost_worklist_part4_part3_part2.py`
(landed `8c3188e35`). The raw-name `_bool_valued` lookups in
`is_python_bool_expr` (`exprtypes.py` ~1080, ~1128) and the record side in
`emit_stmts.py::_record_bool_valued` (~523) were fixed by `7477c2c07`
(name-text keying through `_as_str`/`_as_set`) and are pinned under the
compiled-path model by `test_gir_slot_kind_compiled_model.py`. The five-shape
readings on a from-tree binary are closed in closing commit `eeb3582ba`
(lane `a20n442-gir-selfhost-worklist-part4-pa`; None/bool slots losing their
`'n'`/`'b'` kind bytes on the self-hosted compiled path); do not re-fix
it from this doc.

Still not proven: the self-hosted probe over strings/17, 19, 20
(`test_gir_selfhost_worklist_part4.py`) needs a built binary — the integrator's run,
recorded in the part5 doc. This census is reference-tree evidence only.

## Status (2026-12-13, a20n42 round — pin corrected; probe still blocked on the self-host build)

Branch `work/a20n42-gir-selfhost-worklist-part4`. Verdict: **partial** (one real
coverage fix landed; the three-program self-host acceptance remains unproven and is
a >1h integrator programme, scoped exactly below).

Landed this round (coverage, no production code changed):
- `test_gir_selfhost_worklist_part4_part3_part1.py` corrected: its two identity
  assertions (`resolve_pred is pred`, `emit_pred is pred`) failed on clean master —
  they were the "two identity FAILs" the part5 status recorded as pre-existing.
  The wrappers in `mojo/backend_gimple/emit_exprs.py:53` and
  `mojo/middle/resolve_shared.py:48` are deliberately REAL defs delegating to
  `is_none_literal_expr` (a renamed import becomes a weak stub in the compiled
  compiler; see `resolve_shared.py`'s comment), so identity is the wrong contract.
  The pin now asserts both wrappers AGREE with the shared predicate on every
  truth-table case (the old resolve-only arm answered False for `NoneLiteral()`,
  so agreement still catches a re-split). Red before (2 FAIL, exit 1), PASS after.

Measured this round (HEAD `833796e00`; ancestry of `2924d6b45`, `8c3188e35`,
`d6c9a9042`, `5b145633b`, `8dd4fdad5` verified with `git merge-base --is-ancestor`):
- Census refreshed: still ZERO unpaired `_RuntimeKinded` writers. Four constructor
  sites — `emit_infra.py:9517` (the `mark_runtime_kinded_container` helper body,
  class at `:9496`) and the three paired triples in
  `emit_exprs.py::_lower_tuple_literal` (`:13867`, `:13878`, `:13895`, each
  followed by `_word_mark_slot_kinds` + `_word_mark_runtime_kinded` on the same
  `t`) — and 17 `mark_runtime_kinded_container` calls elsewhere. Anchors drifted
  since `310193c80`: `_list_repr_fn` is now `emit_infra.py:9311`,
  `_LITERAL_SLOT_KIND_LONG` is `emit_exprs.py:13354` (still no `b`/`n` entries),
  `_STRUCT_KIND_BYTE` is `emit_infra.py:9459` (still no `bool`),
  `_list_literal_slot_kind` is `emit_exprs.py:13032`.
- Pinned tests PASS: `test_gimple_list_repr_precedence.py`,
  `test_rowless_list_repr.py`, `test_ptr_registry.py --group kinds_table` (4/4),
  `test_gir_selfhost_worklist_part4_part1.py --pins` (3/3),
  `test_gir_selfhost_worklist_part4_part4.py` (all),
  `test_gir_selfhost_worklist_part4_part3_part2.py` (`ipnb`/`n`/`bb`/`ii`),
  and the corrected part3-part1 pin above.
  `test_mixed_kind_name_representation.py` (named in the part5 Acceptance) sat
  in the memslot admission queue for 20+ minutes under fleet load and never
  spawned its test child in this lane, so it is NOT counted as a pass here;
  re-run it with step 3 below.
- Reference end-to-end: `tools/pydiff.py` over strings/17, 19, 20 under memslot
  (8 GB) — `3 programs: OK 3` against CPython.
- Done-when test as designed: `env -u SELFHOST_OUT python3
  test_gir_selfhost_worklist_part4.py` FAILS (exit 1) — cannot pass by accident,
  not yet run against a built binary.

Not re-measured this round, by provenance: the self-host build. It was measured
FAILING today at `269636925` (commit `c2395a921`: 34 gcc error lines —
`fire_compiler.py` `_parse_stmt` semicolon sites, `myinterpreter.py`
`_assign_target` shape + `_clscell_*` members, `gimple_codegen.py`
`_expand_sole_spread_into_fixed_slots`; peak 15.5 GB, no binary produced), and no
commit in `269636925..833796e00` touches those three loci (`git log -S
_parse_stmt` / `-S _assign_target` / `-S _expand_sole_spread_into_fixed_slots`
over that range is empty; the two parser commits in range touch other functions).
That break is owned by the parked xhard build docs, not by any part of this
worklist; re-running a 24 GB build in an 8 GB lane would only re-confirm it.

Exact remaining plan (integrator, in order):
1. Fix the HEAD self-host build break per `c2395a921`'s enumeration (bisect
   `9e5670197..269636925` with `tools/selfhost_probe.py build` per step if the
   single-change hypothesis does not pan out).
2. Build once, absolute out dir:
   `python3 tools/memslot.py --gb 24 --minutes 240 --label <label> -- python3
   tools/selfhost_probe.py build <abs-out>` (measured peak 15.5 GB).
3. `SELFHOST_OUT=<abs-out> python3 test_gir_selfhost_worklist_part4.py` — asserts
   strings/17, 19, 20 `identical` plus a `mojo_repr_list_kinds (` call in each
   self-hosted `.ci` wherever the reference has one. Also run the part1/part2/
   part3 done-when tests against the same binary.
4. Decision branches if a shape differs (fix on the owning part's doc): strings/17
   list tag → part1 (landed; re-check `_lower_list_literal` /
   `_append_container_word_element`); strings/20 tuple → part2 (landed; returned-
   tuple residue → `gen._return_value_slot_kinds`, recorded on part2); strings/19
   `set_kinds` bytes → part3-part3 (parked xhard: raw-name `_bool_valued` lookups
   in `is_python_bool_expr`, `exprtypes.py`, vs `_record_bool_valued` in
   `emit_stmts.py`). Do not touch `_LITERAL_SLOT_KIND_LONG` / `_STRUCT_KIND_BYTE`
   unless the runtime row alone cannot carry a shape.
5. On a full pass: delete the part2, part3 and part5 docs in the same commit, fix
   their citations (`bugs/hard/README.md` rows, SPLIT lines), and run
   `python3 tools/dangling_doc_refs.py --ratchet` until clean. This umbrella doc
   itself stays — deleting it is the owner's once every part is closed (part5
   plan, step 4).

Blockers: the 24 GB self-host build (xhard programme above) and its memslot queue
under fleet load. No code blocker is known on the reference path. This doc must
not be deleted on the reference-path results above alone.

### 2026-12-14 round (a20n414): part 4 part 3 closed — `strings/19` probe `identical`

- Part 4 part 3 (the `b`/`n` slot-kind bytes and the runtime kinds row —
  `None`/bool slots losing their `'n'`/`'b'` bytes on the self-hosted compiled
  path) is deleted in this commit. A sole from-tree fleet-form gb30/240
  self-host build succeeded (exit 0, peak 20.1 GB; fleet green `3169f082c` is
  an ancestor of this base, and the owed delegating-defs fix `a700544b9` plus
  the shared `is_none_literal_expr` predicate are on this tree; no sibling or
  CAS binary was used), then the part's done-when test printed
  `19_repr_containers identical; kinds rows include ipnb and n` (exit 0), and
  a direct probe printed `identical (0 diff lines)`. The self-hosted `.ci`
  kinds rows are `['ipnb', 'ii', 'il', 'il', 'ii', 'ddd', 'pp', 'n']`,
  matching the reference row for row, including `'n'` for the inner `[None]`
  of `{"outer": {"inner": [None]}}` — no `'i'` substituted for a `None`/`bool`
  slot, and no `_struct_slot_kinds` static row needed. Fresh reference half
  this round: `tools/pydiff.py` on `strings/19` = `1 programs: OK 1`, the
  whole-file reference rows above, interpreter byte-identical to CPython, and
  the part 1/part 2 pins plus the named neighbours green.
- The SPLIT line above is repaired (part 4 part 3 removed), the hard-index
  row is removed, and the descendant docs' citations of the deleted doc are
  rewritten to name the bug instead of the deleted path, all in this commit.
  This umbrella doc stays open; the descendant part 3 sub-part on raw-name
  `_bool_valued` lookups stays open on its own Done-when — no verdict for its
  shapes is claimed here. No production code was touched this round.

## Status (2026-12-14, a20n417: part2 strings/20 tuple runtime-kinded closed on a from-tree binary)

The tuple-literal part (strings/20: `repr((None,))`, `repr((True, 2.5))`,
`repr((1, (2,), [3]))` routing through `mojo_repr_list_kinds`) is deleted in
closing commit `a8f8df18b` (lane a20n417-gir-selfhost-worklist-part4-pa).
Evidence on this tree (base `b2f40d4f0`; fleet green `3169f082c` an ancestor):
reference `test_gimple_list_repr_precedence.py` PASS exit 0; sole from-tree
build (`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`) exit 0, peak 16.8 GB, no nested
memcap and no sibling/CAS binary; `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4_part2.py` 2 tests OK, probe
`20_tuple_repr identical (0 diff lines)`, 4 `mojo_repr_list_kinds (` calls in
the probe `.ci`. No production code touched this round (the tuple pairing
landed earlier in `2924d6b45`), so no stdlib/test_gimple baseline is owed.
This umbrella and the remaining parts stay open for their own Done-when.

## Status (2026-12-14, a20n374 round — reconciliation vs master; reference half fresh-green; fleet verdict pending a20n320's landing, no duplicate gb30, doc stays)

Branch `work/a20n374-gir-selfhost-worklist-part4`, base `9ced40c0c`
(master was `70ef75266` at check time — a20n372's part3 round-2 status,
not in this branch's base; this round edits only this umbrella doc).
Verdict: **partial** (reconciliation + fresh reference evidence; the
three-program self-host acceptance is still unproven).

Reconciliation of the split parts against master:

- part4-part4 (remaining writers/readers audit): doc ABSENT on this
  tree and on master; its writer audit landed as `5b145633b` (commit
  verified present). This was the only sub-part doc deleted since the
  2026-12-11 census.
- part1: doc live, latest status a20n79 (planning round).
- part2: doc live, latest status a20n338 round 3 (reference fresh-green,
  doc stays).
- part3: doc live, latest status a20n372 round 2 ON MASTER (`70ef75266`,
  reference fresh-green, fleet pending, doc stays).
- part3-part3: doc live in `bugs/hard/`, latest status
  a20n296 round 2 (fresh gb30 RED at a pre-scan-fix base; doc kept).
- part3-part3-part3: doc live (top-level `bugs/`), latest status a20n341
  (reference guards green, no gb30, doc retained).
- part5 (integration): doc live, latest status a20n259 (gb30 build
  attempt gcc-red at a pre-scan-fix base; doc stays open).
None of parts 1, 2, 3, 3-part3(-part3) or 5 has a deleted doc or a
committed fleet-green verdict on master, so the umbrella acceptance
(above) is not yet met. The scan fix `b4c7e0669` (landed via
`237042a19`) IS an ancestor of HEAD (`--is-ancestor` verified).

Census refreshed at `9ced40c0c` (grep over `mojo/backend_gimple/*.py`):
still ZERO unpaired `_RuntimeKinded(` writers. Four constructor sites:
the helper body `emit_infra.py:9576` (`mark_runtime_kinded_container`
def `:9564`, `class _RuntimeKinded` `:9555`) and the three paired
triples in `emit_exprs.py::_lower_tuple_literal` (`:14101`, `:14112`,
`:14129`, each immediately followed by `_word_mark_slot_kinds(t)` and
`_word_mark_runtime_kinded(t)` on the same `t` — read in tree this
round). 17 `mark_runtime_kinded_container(gen, ...)` calls elsewhere.
Anchors drifted again: `_list_repr_fn` is now `emit_infra.py:9372`,
`_STRUCT_KIND_BYTE` `:9518` (has `'none': 'n'`, still no `bool`),
`_LITERAL_SLOT_KIND_LONG` is `emit_exprs.py:13588` (still no `b`/`n`),
`_list_literal_slot_kind` is `emit_exprs.py:13266`,
`is_none_literal_expr` is `mojo/middle/exprtypes.py:1013`.

Reference half FRESH PASS this round (each under `tools/memslot.py
--gb 8` unless noted):
- `tools/pydiff.py` over strings/17, 19, 20: `3 programs: OK 3`
  against CPython (peak 0.8 GB).
- `test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT` unset:
  FAILS (exit 1) naming the env var — by design; not yet run against
  a from-tree binary.
- `test_gir_selfhost_worklist_part4_part1.py --pins`: 3/3 PASS.
- `test_gir_selfhost_worklist_part4_part4.py`: all PASS.
- `test_gir_selfhost_worklist_part4_part3_part1.py`: PASS (agreement
  pin corrected in the a20n42 round).
- `test_gir_selfhost_worklist_part4_part3_part2.py`: PASS (`ipnb`/`n`/
  `bb`/`ii` shapes).
- `test_rowless_list_repr.py`: PASS.
- `test_ptr_registry.py --group kinds_table`: 4/4 PASS.
- `test_gimple_list_repr_precedence.py`: PASS.
- `test_mixed_kind_name_representation.py`: PASS, all 20 cases —
  this closes the a20n42 round's unmeasured item (it had sat in the
  admission queue 20+ minutes then; it admitted and passed here).

Fleet verdict deliberately NOT taken this round (no duplicate gb30):
the regression lane a20n320's fleet-form gb30 build, running when
this round started, finished exit 0 with peak 17.7 GB and produced
`mojo_selfhost` — but on ITS tree (branch tip `237042a19` plus
uncommitted changes to `module_gen.py` `_ctor_sym` and `test_gimple.py`
in its worktree; no confirming commit on its branch, and the
regression doc on master still reads fleet-confirmation-pending).
A sibling binary on a differently-modified tree is never proof for
this tree, and a plain gb30 from this tree would most likely stop at
that same `_ctor_sym` locus. No probe verdict is claimed here.

Exact remaining steps (unchanged bar, integrator/fleet order):
1. a20n320 lands its `module_gen.py` fix and reports fleet green on
   master (its regression doc's Done-when: build exit 0, ladder
   prints 1, one GIR probe `identical`, `stdlib-syntax` exit 0).
2. Fleet-form gb30 build from THIS tree (absolute out dir, no nested
   memcap), then `SELFHOST_OUT=<out> python3
   test_gir_selfhost_worklist_part4.py` requiring all three verdicts
   `identical` (not merely OK) plus `mojo_repr_list_kinds (` in each
   self-hosted `.ci` wherever the reference has it; also run the
   part1/part3 done-when tests against the same binary).
3. Any compiled-path touch owes `python3 tools/suite.py
   stdlib-syntax` exit 0 with skip/U counts not increased vs master.
4. On full pass: delete the still-live sub-part docs (part1, part2,
   part3, part3-part3(-part3), part5) in the same commit, fix their
   citations, `--ratchet` to zero-NEW; this umbrella doc itself stays
   until the owner deletes it (a20n42 step 5).

Blockers: a20n320's unlanded fleet confirmation (above). No code
blocker is known on the reference path. This doc must not be deleted
on the reference-path results above alone. No production code changed
this round (doc only), so no stdlib/test-gimple baseline run is owed.

## Status (2026-12-14, a20n428: part1 list-literal tag closed on a from-tree binary)

The list-literal part (strings/17: `str([True, None, False])` routing through
`mojo_repr_list_kinds` instead of the generic `_mojo_repr_list`) is deleted in
closing commit `71dac765a` (lane a20n428-gir-selfhost-worklist-part4-pa).
Evidence on this tree (base `289ef1ea6`; fleet green `3169f082c` and the
`fire.py` link form `9cca6c7ca` verified ancestors): sole from-tree fleet-form
build (`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`, no nested memcap, no sibling/CAS
binary) exit 0, peak 16.9 GB; `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4_part1.py` exit 0 (pins 3/3 plus probe
`identical`); direct probe `17_str_repr_bool_none identical (0 diff lines)`,
self-hosted `.ci` byte-identical to the reference (`cmp`), 1x
`mojo_repr_list_kinds (`, 0x `_mojo_repr_list`. Fresh reference half: the
part1 pins and the named neighbours green, the reference dump 1x kinds /
0 generic. No production code was touched this round (the tag writers landed
earlier through `mark_runtime_kinded_container`), so no
stdlib/test_gimple baseline run is owed. The SPLIT line above is repaired
(part1 removed), the part5 descendant's citations of the deleted doc are
rewritten to name the shapes, and the hard-index row is removed, all in the
closing commit; `--ratchet` exit 0 zero-NEW. This umbrella and the remaining
parts stay open for their own Done-when.

## Status (2026-12-14, a20n436: part5 integration closed — all three programs identical on a from-tree binary)

The integration part (strings/17, 19 and 20 all `identical` under the
self-hosted binary, with `mojo_repr_list_kinds (` wherever the reference has
it) is deleted in closing commit `8192ee09e` (lane
`a20n436-gir-selfhost-worklist-part4-pa`). Evidence on this tree (base
`fe4f2c0d9`; fleet green `3169f082c` and the scan fix `b4c7e0669` verified
ancestors with `git merge-base --is-ancestor`, as are the three owning
closures: strings/17 by a20n428, strings/19 by a20n414, strings/20 by
a20n417): fresh reference half — `test_gimple_list_repr_precedence.py`
PASS, `test_rowless_list_repr.py` PASS, `test_ptr_registry.py --group
kinds_table` 4 passed, `test_mixed_kind_name_representation.py` PASS (all
20 cases), and `tools/pydiff.py` over strings/17, 19, 20 `3 programs: OK 3`
against CPython; with `SELFHOST_OUT` unset the Done-when test fails (exit 1)
by design. Sole from-tree fleet-form build (`tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`, no nested
memcap, no sibling/CAS binary) exit 0, peak 20.2 GB, producing
`mojo_selfhost`; `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` OK (1 test); direct probe printed
`17_str_repr_bool_none identical (0 diff lines)`, `19_repr_containers
identical (0 diff lines)` and `20_tuple_repr identical (0 diff lines)`,
with `mojo_repr_list_kinds (` calls in the self-hosted `.ci` files (1x, 2x
and 4x respectively). No production code was touched this round (the tag
writers and `b`/`n` detection landed earlier; see the 2026-12-13 census
above for the tag-loss sites), so no stdlib/test_gimple baseline run is
owed. The SPLIT line above is repaired (part5 removed) and the hard-index
row is removed in the closing commit; `--ratchet` exit 0 zero-NEW. This
umbrella doc itself stays — deleting it is the owner's once every part is
closed.

## Status (2026-12-14, a20n442: five-shape self-host binary readings closed — corpus identical)

The five-shape binary half (None/bool slots losing their `'n'`/`'b'` kind
bytes on the self-hosted compiled path) is deleted in closing commit
`eeb3582ba` (lane `a20n442-gir-selfhost-worklist-part4-pa`), together with its parent
part doc. Evidence on this tree (base `71962515a`; fleet green `3169f082c`
and the scan fix `b4c7e0669`, the paren fix `be0babcb7`, the green-build
measurement `879acb224` and the earlier gcc fix `0df15425b` verified
ancestors with `git merge-base --is-ancestor`): fresh reference half —
`test_gir_selfhost_worklist_part4_part3_part1.py`, `..._part2.py` (4/4),
`..._part3.py`, `..._part3_part1.py`, `..._part3_part2.py` (7/7 + corpus),
`..._part3_shapes.py`, `test_gir_slot_kind_compiled_model.py`,
`test_rowless_list_repr.py`, `test_ptr_registry.py --group kinds_table`
(4/4), `test_gimple_list_repr_precedence.py` PASS, and `tools/pydiff.py`
over strings/19 `1 programs: OK 1` against CPython; with `SELFHOST_OUT`
unset the Done-when test fails (exit 1) by design;
`test_mixed_kind_name_representation.py` not run (machine not quiet:
90/96 GB memslot reserved, load ~10-15; the acceptance makes that guard
conditional on quiet). Sole from-tree fleet-form build (`tools/memslot.py
--gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`,
no nested memcap, no sibling/CAS binary) exit 0, peak 17.5 GB, producing
`mojo_selfhost`; `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4_part3.py` PASS (exit 0): direct probe
`19_repr_containers identical (0 diff lines)`, corpus kinds rows
`['ipnb', 'ii', 'il', 'il', 'ii', 'ddd', 'pp', 'n']` (includes `ipnb` and
`n`, no `'i'` in a None/bool slot). Five-shape binary readings from the
self-hosted `.ci` (expected `n`/`b`/`b`/`ipnb`/`n`): `[None]` rows `['n']`,
`[True]` rows `['b']`, `[b]` (name-bound bool) rows `['b']`,
`[1, "two", None, True]` rows `['ipnb']`, dict-nested inner `[None]` rows
`['n']` — no shape reads `'i'`, so no detection arm is blamed and no code
was changed (the detection fixes landed earlier in `d6c9a9042` and
`7477c2c07`). Shape verdicts printed alongside: shapes 2-5 `identical`;
shape1 `[None]` full-.ci `DIFFERENT` (397 diff lines in the repr-cluster
dispatch helpers, not the kinds row) — the Done-when test, by design,
row-checks shapes and verdict-checks only the corpus file, and the ADAPT
status on the deleted doc recorded this same shape1 caveat. No production
code was touched this round, so no stdlib/test_gimple baseline run is
owed. The parent doc (with its SPLIT line) and the owned doc are removed
in the closing commit, the hard-index row is removed, and citations are
rewritten to name the bug and the closing commit; `--ratchet` exit 0
zero-NEW. This umbrella doc itself stays.

## Status (2026-12-14, a20n452 census + reference half; binary verdict next)

Base `1fd8d8264` (includes `788a8e2d0`). Census of every SPLIT
child/descendant stem named in this doc, verified with
`git merge-base --is-ancestor <closing> HEAD` and `find bugs -name
'<stem>.md'` (all absent except this umbrella):

| stem | closing commit (ancestor) | doc |
|---|---|---|
| part4-part1 | `71dac765a` (a20n428, strings/17 identical) | absent |
| part4-part2 | `a8f8df18b` (a20n417, strings/20 identical; code `2924d6b45`) | absent |
| part4-part3 | `278a1f8bf` (a20n414, strings/19 identical) | absent |
| part4-part3-part1 | `d6c9a9042` (shared `is_none_literal_expr`) | absent |
| part4-part3-part2 | `8c3188e35` (reference kinds pins) | absent |
| part4-part3-part3 | `eeb3582ba` (a20n442; code `7477c2c07`) | absent |
| part4-part3-part3-part1 | `8ee031ff6` (a20n224) | absent |
| part4-part3-part3-part2 | `210674c0d` (a20n218) | absent |
| part4-part3-part3-part3 | `eeb3582ba` (a20n442, strings/19 identical, five shapes) | absent |
| part4-part4 (SPLIT line) | `5b145633b` (writers/readers audit) | absent |
| part4-part5 | `8192ee09e` (a20n436, strings/17+19+20 identical) | absent |

Tag-loss census refreshed: still ZERO unpaired `_RuntimeKinded(`
writers — four constructor sites (`emit_infra.py:9576` helper body;
`emit_exprs.py:14190/14201/14218` triples in `_lower_tuple_literal`,
each followed by `_word_mark_slot_kinds` + `_word_mark_runtime_kinded`)
and 17 `mark_runtime_kinded_container` calls elsewhere. The recorded
tag set/drop sites above stand.

Fresh reference half this round (memslot gb8, peak 0.6 GB):
`test_gimple_list_repr_precedence.py` PASS,
`test_rowless_list_repr.py` PASS, `test_ptr_registry.py --group
kinds_table` 4/4, `test_mixed_kind_name_representation.py` PASS all
20 cases, `test_gir_selfhost_worklist_part4_part1.py --pins` 3/3,
`_part4.py` all PASS (writer audit), `_part3_part1.py` PASS,
`_part3_part2.py` PASS (`ipnb`/`n`/`bb`/`ii`),
`test_gir_slot_kind_compiled_model.py` PASS, `tools/pydiff.py` over
strings/17, 19, 20 `3 programs: OK 3`, and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT` unset FAILS
exit 1 by design. No production code touched; no test_gimple delta
(baseline 499/19 untouched — this round touches no code in that set).
Binary clause (strings/17, 19, 20 `identical` + `mojo_repr_list_kinds (`
on a from-tree build at THIS base) is next; a20n442's verdict covers
only strings/19, so 17/20 (+19 re-check) need the fresh gb30 probe.

### 2026-12-15 round (a20n452): fresh gb30 build LINK-RED — external ec65 block, doc stays

Sole from-tree fleet-form build at `fbce96c0a` (doc-only on
`1fd8d8264`; `tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`, no nested memcap, no
sibling/CAS binary, no `--no-cache`): **exit 1, peak 15.7 GB, no
`mojo_selfhost` produced**. Link failed with undefined symbols
`__mojo_dispatch_asdict/fields/getattr/is_dataclass/repr_owned/
setattr/shallow_copy`, `__mojo_elem_repr_<Struct>` (per struct),
`__mojo_generic_elem_repr`, `__mojo_repr_dict/list/set`, all
referenced from `fire.o`.

Block, named precisely: at the last-green base `71962515a` the
reflection-dispatch gate in `mojo/backend_gimple/module_gen.py` was
plain `if self.emit_registration_functions:
_emit_reflection_dispatch(self, parts)`; `eaec095e1` (landed via the
`ec65f01d9` merge-resolution, with `4f76c0391`) added
`and not self._extra_no_mangle` at six sites (now `module_gen.py`
`:3805, :20098, :21272, :21336, :31263, :31548`). `_extra_no_mangle`
is the `@export`-name set (`module_gen.py:18999`), also used as the
generic-instance proxy in `_ctor_sym` (`:2780`) — a whole-generator
truthiness test, so in the monolith `fire` closure the root
generator withholds the reflection definitions while inlined code
calls them. Every green build on record for this family
(`eeb3582ba` a20n442 strings/19, `8192ee09e` a20n436 strings/17+19+20,
`ccde47e27`, `a27cfa1e8`, `0fc68eebc`) has a tree containing none of
`eaec095e1`/`4f76c0391`/`ec65f01d9`/`788a8e2d0`/`8d6ab5205`
(`--is-ancestor` verified false against each build commit).
Control: `test_reflection_dispatch_registration_gate.py` PASS 2/2
(memslot gb8, peak 0.0 GB) — ordinary single-TU emission is fine;
the break is monolith registration-gate specific and sits in the
ec65 set owned by lane a20n446 (the same regression as the
`test_gimple.py` 499 passed/19 failed baseline; untouched by this
round, which changed no production code).

Exact closing sequence: (1) a20n446 lands the ec65 fix such that
the monolith root still emits the reflection definitions while the
dylib generic-instance dedup eaec wanted is kept; (2) one fresh
sole gb30 build from that master, absolute out dir; (3)
`SELFHOST_OUT=<out> python3 test_gir_selfhost_worklist_part4.py`
plus direct probes (17, 19, 20 all `identical`, `mojo_repr_list_kinds (`
wherever the reference has it — a20n442's recorded verdict covers
only strings/19, so 17/20 need this fresh probe); (4) only then
delete this doc in the same commit, drop its `bugs/hard/README.md`
row and its token in the parent `GIR_selfhost_worklist.md` SPLIT
line/bullet, and run `python3 tools/dangling_doc_refs.py --ratchet`
to zero-NEW. Verdict this round: **partial** (census + reference
half landed as `fbce96c0a`; binary clause blocked externally as
above). This doc must not be deleted on the reference-path results
alone.

## Status (2026-12-15, a20n460 closing attempt: ec65 link signature cleared, new gcc conflicting-types signature at locus D — fix next in this lane, doc stays)

Base `f780077b9`; ancestry re-checked: `f08ffd1dd` (a20n446 ec65
fix) IS an ancestor of HEAD (`git merge-base --is-ancestor`
verified), as is `ec65f01d9`.

Fresh reference half this round (memslot gb8, peak 0.6 GB):
`test_gimple_list_repr_precedence.py` PASS,
`test_rowless_list_repr.py` PASS, `test_ptr_registry.py --group
kinds_table` 4/4, `test_mixed_kind_name_representation.py` PASS all
20 cases, `test_gir_selfhost_worklist_part4_part1.py --pins` 3/3,
`_part4.py` all PASS, `_part3_part1.py` PASS, `_part3_part2.py` PASS
(`ipnb`/`n`/`bb`/`ii`), `test_gir_slot_kind_compiled_model.py` PASS,
`tools/pydiff.py` over strings/17, 19, 20 `3 programs: OK 3`, and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT` unset FAILS
exit 1 by design. No production code touched yet this round.

Sole from-tree fleet-form build (`tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`,
no nested memcap, no sibling/CAS binary, no `--no-cache`):
**exit 1, peak 18.1 GB, no `mojo_selfhost` produced** — but the
signature is NOT a20n452's ec65 link-red: zero undefined
`__mojo_dispatch_*`/`__mojo_elem_repr_*` symbols (the locus-C
registration gate fix holds at link-name level). The build now
dies earlier, at gcc compiling `fire.ci`: **415 `conflicting
types` diagnostics over 233 unique symbols**, every measured pair
spelling the first parameter (or a struct-pointer parameter)
`GimpleGen *` in one declaration and `void *` in another
(62 pairs void*-first vs GimpleGen-first in one direction, 38 in
the other; `CallExpr *`/`FunctionDef *`/`StructDef *` likewise
rewritten to `void *` on one side).

Root cause, named precisely: a20n446 locus D (`a39b3261e`, in
`f08ffd1dd`) `_gmp_emit_imported_symbol_stubs`
(`mojo/backend_gimple/module_gen.py`, the `a20n446 (warnings TU)`
block): foreign `Capitalized *` parameter types are rewritten to
`void *` whenever `_sym_rec is None` and the type is absent from
this gen's `_struct_typedef_texts`. That dict is per-instance and
empty in importer gens of a `do_imports` monolith compile, while
the assembled TU's typedefs (root struct-defs pass) spell
`GimpleGen *` — so an importer compiled before the definition
emits a `void *` extern that clashes with the definition's own
`GimpleGen *` prototype. Both green bases on record
(`71962515a` a20n442, `fbce96c0a` a20n452 — the latter reached the
link stage, so its `fire.ci` was gcc-clean) verifiably do NOT
contain `a39b3261e` (`--is-ancestor` false against each); the
a20n446 eighth entry explicitly did not re-run the self-host
build, so the overreach was unmeasured there.

Exact next locus (this lane, in order): (1) gate the
foreign-pointer rewrite on `not self.do_imports` — the same
discriminator `_def_in_this_tu` already uses a few lines above
(`do_imports` = whole-program inline TU, typedefs present,
definition spelling must stand; per-file/link TUs keep locus D,
so the warnings pin stays the per-file half); keep the
mid-list-`...` truncation, which is valid-C repair in any TU.
(2) Pin both halves: `test_dylib_warnings_extern_spelling.py`
stays green (per-file rewrite intact) plus a `do_imports`
two-module spelling pin that is red before the gate and green
after. (3) Owed verification for the compiled-path touch:
`build_stdlib_dylib.py` rc0 with skip count not increased,
`stdlib-syntax` exit 0 with `U` not increased, targeted
`test_gimple.py`. (4) One fresh sole gb30 build; only on exit 0,
`SELFHOST_OUT=<out> python3 test_gir_selfhost_worklist_part4.py`
plus direct probes strings/17, 19, 20 `identical` with
`mojo_repr_list_kinds (` counts, then delete this doc + hard-README
row + parent SPLIT token + `--ratchet` zero-NEW, per the closing
sequence above. Verdict this round: **partial** (reference half +
build measurement landed; binary clause blocked at locus D,
fixable in-tree as scoped). This doc must not be deleted yet.

## Status (2026-12-15, a20n460 second entry: locus D fixed + build GREEN; probes DIFFERENT registration-only — compiled GimpleGen construction block, doc stays)

Locus D fix landed as `aa0015aa2`: the foreign-`Capitalized *` →
`void *` rewrite in `_gmp_emit_imported_symbol_stubs` is gated on
`not self.do_imports` (per-file/link TUs keep it; the mid-list
`...` truncation stays ungated), with the STRUCTPARAM case added
to `test_gimple_symbol_decl_agreement.py` (red gate-off:
extern `(void * g, ...)` vs definition `(Gadget * g, ...)` in the
mutual-import cycle; green gate-on) and that test's sweep
normalized for the C-compatible `()` vs `('...',)` pair (231
pre-existing builtin lines since locus J; gcc accepts both forms
in one TU). Owed verification, all fresh: warnings pin 3/3 PASS,
reflection-gate pin PASS, header scan 102/0,
`build_stdlib_dylib.py` rc0 (254 modules, export table 1351/1352,
peak 3.4 GB — same single lazy-undefined as a20n446),
`tools/suite.py stdlib-syntax` exit 0 (peak 4.4 GB) and
`compile_stdlib.py` verbatim `FAILED: 0 (0 expected, 0 unexpected)`,
`test_gimple.py` 517 passed / 0 failed.

Fresh sole gb30 build from the fixed tree (`tools/memslot.py
--gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`, no nested memcap, no sibling/CAS binary): **exit 0,
peak 17.9 GB, `mojo_selfhost` produced** — the a20n452 link-red
and the locus-D gcc-red are both cleared.

Probes on that binary, however, are **DIFFERENT** (not the
kinds verdict — the kinds routing itself matches):
`17_str_repr_bool_none DIFFERENT (31 diff lines)`,
`19_repr_containers DIFFERENT (57)`, `20_tuple_repr DIFFERENT
(51)`; `mojo_repr_list_kinds (` counts in the self-hosted `.ci`
are 1/2/4, exactly the reference counts. Every diff line is a
registration constructor present in the reference `.ci` and
absent in the binary's (`__mojo_register_getattr_*`,
`__mojo_register_str_pool_*` incl. its `mojo_str_register` body,
`__mojo_register_classes_*`, classattr reader, struct repr/str
registrations). Minimal repro: trivial `print(1)` — binary
`--dump-full` emits the (unconditional) dispatch definitions but
**0 `__mojo_register_*`**; the reference emits 8.

Second locus attempted (`5d2dab269`): gates tested
`not self._ctor_no_mangle`; changed all 8 sites to the file's
compiled-safe idiom `len(self._ctor_no_mangle) == 0`
(`len(self._dispatch_tables) > 0` precedent). Reference-side
identical (reflection gate, warnings, decl-agreement,
test_gimple 517/0 all PASS), and a second fresh gb30 build is
again **exit 0, peak 17.7 GB** — but the binary's probes are
byte-for-byte the same DIFFERENT (31/57/51, trivial probe still
0 registrations). So pointer-truthiness was not the (only)
cause: the str-pool site gates ONLY on this snapshot
(`module_gen.py` `if len(self._ctor_no_mangle) == 0:`), yet the
binary still takes the False branch, upstream of the test.

Discriminators measured: (i) the same pattern in isolation — a
small class with `set(no_mangle)` field + tri-state
`flag is None` bool field — reference-compiled and run prints
the correct values (truthy/0/False/1 vs CPython
True/0/False/1), so the pattern is sound in compiled C;
(ii) the binary's link-mode `build` segfaults separately in
`build_config_optional_unit_namespace` (a different compiled
fragility, not this doc's path). Remaining named block: how the
compiled `_run_pipeline` (and temp_gen) constructions of the
12-parameter `GimpleGen.__init__` evaluate `no_mangle` /
`emit_registration_functions` in the binary — constructor kwarg
packing from compiled callers, the locus K/J sig-registry family
(a20n446-owned; there is no `GimpleGen___init__` row in
`_SELFHOST_SIGS`). Exact next steps: (1) instrument or
dump-inspect the compiled `GimpleGen.__init__` call from
`_run_pipeline` (gb30 `SELFHOST_PROBE_DEBUG=1` build + lldb, or
a reference dump of the `__init__` C vs the compiled caller's
packing) to name which parameter lands wrong; (2) fix at that
packing/sig site, not at the gates; (3) rebuild gb30, require
probes 17/19/20 `identical` (not merely build-green), then the
closing deletion sequence above. Verdict this round:
**partial** (locus D landed + build green twice; binary clause
blocked at compiled construction, precisely named). This doc
must not be deleted on a green build alone.

## Status (2026-12-15, a20n471: ancestry re-checked; sole gb30 build RED at 63123f506 on a new int-conversion signature — probes not runnable, doc stays)

Ancestry re-checked at round start and again at conclusion
(`git merge-base --is-ancestor`): HEAD was `63123f506` == master;
`c4450e721` (prototype-spelling fix) and `aa0015aa2` (predecessor's
locus-D gate, kept master-side by the `63123f506` land) are both
ancestors of master. Master moved mid-round to `27deb359c`
(a20n458 DONE land plus the gate-gimple-lint / fstring integrates;
the diff to this tree touches `emit_exprs.py`, `emit_infra.py`,
`infra_infer.py` and `runtime/fire_runtime.c` among the compiled
path). Lane a20n470's compiled-output fix `ac0b60267` (mojo_set_copy
runtime-kind dispatch; `GimpleGen` `arch` /
`emit_registration_functions` None-sentinel parameters
unannotated) exists on its own branch only: NOT an ancestor of
master and NOT an ancestor of HEAD at the concluding re-check,
and its own message records its gb30 repro/probes as still owed.
So the ctor-family locus remains a20n470's, not duplicated here.

Census of descendants re-verified this round: zero
`GIR_selfhost_worklist-part4-part*.md` docs and zero part5 docs
remain (`find bugs`), and every closing commit in the 2026-12-14
census table above (`71dac765a`, `a8f8df18b`, `278a1f8bf`,
`d6c9a9042`, `8c3188e35`, `eeb3582ba`, `8ee031ff6`, `210674c0d`,
`5b145633b`, `8192ee09e`, plus code `2924d6b45` / `7477c2c07`) is
an ancestor of HEAD. This umbrella is the only part-4 doc left.

Fresh reference half this round (memslot gb8): `tools/pydiff.py`
over strings/17, 19, 20 — `3 programs: OK 3` against CPython
(peak 0.9 GB, exit 0); `test_gir_selfhost_worklist_part4.py` with
`SELFHOST_OUT` unset FAILS (exit 1) by design.

Sole gb30 build MEASURE this round (`tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build <abs-out>`,
no nested memcap, no sibling/CAS binary, no `--no-cache`):
**exit 1, peak 17.6 GB, no `mojo_selfhost` produced**. This
contradicts the predecessor's lane-tree greens (`aa0015aa2`,
`5d2dab269`, pre-merge): at the landed `63123f506` tree the build
is RED, on a signature distinct from both a20n452's ec65 link-red
(zero undefined dispatch/repr symbols here) and a20n460's locus-D
conflicting-types red (zero `fire.ci` diagnostics here). Verbatim:
7 `error:` diagnostics, all `passing argument 3 of
'myinterpreter_Interpreter__is_instance' makes pointer from
integer without a cast [-Wint-conversion]`, at
`myinterpreter.py:4706` (columns 58 and 60), `:4752` (column 65),
`:4775` (columns 61 and 65) and `:6061` (column 61) — four call
lines passing a string-literal class name to
`Interpreter._is_instance(self, obj, class_name)`
(`myinterpreter.py:8110`), where the compiled caller types
argument 3 as an integer against the definition's pointer
parameter. Whether the a20n458 integrates now on master
(`63123f506..27deb359c`) clear this quoting is UNVERIFIED: no
second gb30 was taken this round (sole-build rule), and that
range does not touch `myinterpreter.py`.

Probes strings/17, 19, 20 therefore could not be taken this
round (no binary). The last recorded probe verdict stands
unchanged from the a20n460 entry above: `17` DIFFERENT (31 diff
lines), `19` DIFFERENT (57), `20` DIFFERENT (51), every line
registration-constructor family, kinds counts 1/2/4 matching the
reference. No identical claim is made.

Exact closing sequence: (1) a20n470 lands its fix on master
(the `ac0b60267` locus or its successor) and the int-conversion
build-red above is cleared — rebuild on master at or after
`27deb359c` plus that fix; if `:4706/:4752/:4775/:6061` still
diagnose, fix argument-3 typing at those call sites / the
`_is_instance` signature on its owning lane, not here; (2) one
fresh sole gb30 build from that master, absolute out dir;
(3) probes strings/17, 19, 20 all `identical` (not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4, plus
`SELFHOST_OUT=<out> python3 test_gir_selfhost_worklist_part4.py`;
(4) only then delete this doc in the same commit, drop its
hard-index row and its token in the parent SPLIT line, rewrite
inbound citations to name the bug and the closing commit, and
run the dangling-refs ratchet to zero-NEW. Verdict: **partial**
(ancestry + census + reference half + sole build measurement
landed; binary clause blocked first by the int-conversion red,
then by the unlanded a20n470 ctor fix). This doc must not be
deleted on reference-path results or on the predecessor's
lane-tree greens. No production code touched this round.

## Status (2026-12-15, a20n484: ancestry first — `126e6bd29` NOT on master; census + fresh gb8 reference half, no gb30 taken, doc stays)

Lane `a20n484-gir-selfhost-worklist-part4`, branch
`work/a20n484-gir-selfhost-worklist-part4`, base HEAD `c8e5156cd`
(== master at round start and at the concluding re-check).
Verdict: **partial** (reference-only round; binary clause not
taken, for the reason named first below).

Ancestry FIRST (and re-checked before concluding, before any
build could be queued): `126e6bd29` (a20n470 `_is_instance` fix:
annotate `Interpreter._is_instance` `class_name: str`, plus its
pin) is **NOT** an ancestor of HEAD or of master
(`git merge-base --is-ancestor` NO/NO); `git branch --contains
126e6bd29` names only `work/a20n470-gir-selfhost-compiled-output-d`.
The ctor locus `ac0b60267` IS already on master (ancestor YES),
so that locus is not duplicated here. At this HEAD the wall
source is still present unannotated: `myinterpreter.py:8110`
`def _is_instance(self, obj, class_name):`, with the external
`<MojoClass>.interpreter._is_instance(f, '<literal>')` call sites
at `:4706`, `:4752`, `:4775`, `:6061` (grep this round). Per the
lane instruction the wait-free path was taken: **no gb30 build
was queued this round**, so no new build wall is recorded here
and no binary/probe verdict is claimed; the last recorded probe
verdict remains a20n460's (17/19/20 DIFFERENT 31/57/51,
registration-only, kinds counts 1/2/4).

Census refreshed at `c8e5156cd`: still ZERO unpaired
`_RuntimeKinded(` writers. Four constructor sites by AST walk
over `mojo/backend_gimple/*.py`: the helper body
`emit_infra.py:9866` (`mark_runtime_kinded_container` def
`:9854`, `class _RuntimeKinded` `:9845`) and the three paired
triples in `emit_exprs.py::_lower_tuple_literal` (`:14461`,
`:14472`, `:14489`, each immediately followed by
`_word_mark_slot_kinds(t)` + `_word_mark_runtime_kinded(t)` on
the same `t`, read in tree this round), plus 17
`mark_runtime_kinded_container(gen, ...)` calls elsewhere.
Anchors at this HEAD: `_list_repr_fn` `emit_infra.py:9662`,
`_STRUCT_KIND_BYTE` `:9808` (has `'none': 'n'`, still no
`bool`), `_LITERAL_SLOT_KIND_LONG` `emit_exprs.py:13948`
(still no `b`/`n`), `_list_literal_slot_kind` `:13626`,
`is_none_literal_expr` `mojo/middle/exprtypes.py:1013`.
Descendants: zero `GIR_selfhost_worklist-part4-part*.md` and
zero part5 docs under `bugs/` (`find` this round); every
closing commit in the 2026-12-14 census table above, plus code
`2924d6b45`/`7477c2c07` and ctor `ac0b60267`, is an ancestor of
HEAD (each `--is-ancestor` verified); `126e6bd29` is the sole
named commit that is NOT. This umbrella is the only part-4 doc
left; the parent `GIR_selfhost_worklist.md` SPLIT line still
names part4 and `bugs/hard/README.md:18` still carries its row
— both correctly stay until the closing sequence below lands.

Fresh reference half this round (each `tools/memslot.py --gb 8`,
exit 0 unless noted): `tools/pydiff.py` over strings/17, 19, 20
`3 programs: OK 3` against CPython (peak 0.8 GB);
`test_gimple_list_repr_precedence.py` PASS;
`test_rowless_list_repr.py` PASS;
`test_gir_selfhost_worklist_part4_part1.py --pins` 3/3 PASS;
`test_gir_selfhost_worklist_part4_part4.py` all PASS (writer
audit + sentinel-reader contract);
`test_gir_selfhost_worklist_part4_part3_part1.py` PASS;
`test_gir_selfhost_worklist_part4_part3_part2.py` PASS
(`ipnb`/`n`/`bb`/`ii`); `test_gir_slot_kind_compiled_model.py`
PASS; `test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); `test_mixed_kind_name_representation.py` PASS
all 20 cases; and `test_gir_selfhost_worklist_part4.py` with
`SELFHOST_OUT` unset FAILS (exit 1) by design. No production
code touched; no stdlib/test_gimple delta owed.

Exact closing sequence (unchanged bar, updated ownership):
(1) a20n470 lands `126e6bd29` (or its successor) on master —
re-verify ancestry against the then-master FIRST, before
queueing any build; do not duplicate the `class_name: str`
annotation here. `ac0b60267` (ctor locus) is already landed.
(2) Sole gb30 fleet-form build from that tree, absolute out
dir, no nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`. (3) Probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4, plus
`SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; if the probes still
read DIFFERENT registration-only, the fix is at the compiled
construction/packing site on its owning lane, not here. (4)
Only then delete this doc in the same commit, drop its
`bugs/hard/README.md` row and its token in the parent
`GIR_selfhost_worklist.md` SPLIT line, rewrite inbound
citations to name the bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
This doc must not be deleted on reference-path results alone.

## Status (2026-12-15, a20n487: ancestry re-checked — both loci on master; fresh gb8 reference half PASS, sole gb30 build next)

Ancestry re-checked at `f1e74b1f8` (this worktree's HEAD, descendant of
`c9de66bc4`): `126e6bd29` (`_is_instance` fix) IS an ancestor of HEAD,
and `ac0b60267` (ctor fix) IS an ancestor of HEAD (`git merge-base
--is-ancestor` YES for both, and for `c9de66bc4`). The a20n484 wait is
therefore lifted: a20n470's measurement on `c9de66bc4` (gb30 rc0
linked, strings/17, 19, 20 `identical`, corpus 288/314) plus the two
landed loci unblock the closing sequence below.

Fresh reference half this round (each `tools/memslot.py --gb 8`,
exit 0 unless noted): `tools/pydiff.py` over strings/17, 19, 20
`3 programs: OK 3` against CPython (peak 0.5 GB);
`test_gimple_list_repr_precedence.py` PASS;
`test_rowless_list_repr.py` PASS;
`test_gir_selfhost_worklist_part4_part1.py --pins` 3/3 PASS;
`test_gir_selfhost_worklist_part4_part4.py` all PASS (writer audit);
`test_gir_selfhost_worklist_part4_part3_part1.py` PASS;
`test_gir_selfhost_worklist_part4_part3_part2.py` PASS
(`ipnb`/`n`/`bb`/`ii`); `test_gir_slot_kind_compiled_model.py` PASS;
`test_ptr_registry.py --group kinds_table` 4/4 PASS;
`test_mixed_kind_name_representation.py` PASS all 20 cases;
`test_gimple.py` **529 passed, 0 failed** (the
merged baseline, own fresh delta at this base, peak 2.0 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT` unset FAILS
(exit 1) by design. No production code touched.

Binary clause next, unchanged bar: one sole fleet-form gb30 build
from this tree (`tools/memslot.py --gb 30 --minutes 240 --label
a20n487-build -- python3 tools/selfhost_probe.py build <abs-out>`,
no nested memcap / sibling / CAS binary, no `--no-cache`), then
probes strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4, plus
`SELFHOST_OUT=<abs-out> python3 test_gir_selfhost_worklist_part4.py`
PASS. Only then delete this doc in the same commit, drop its
`bugs/hard/README.md` row and its token in the parent
`GIR_selfhost_worklist.md` SPLIT line, rewrite inbound citations to
name the bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW. This doc
must not be deleted on reference-path results alone.

## Status (2026-12-15, a20n487 second entry: sole gb30 build GREEN but probes crash DIFFERENT on the merged tree — master-side regression in `418c53a7e`, doc stays)

Sole from-tree fleet-form build (`tools/memslot.py --gb 30
--minutes 240 --label a20n487-build -- python3
tools/selfhost_probe.py build <abs-out>`, no nested memcap, no
sibling/CAS binary, no `--no-cache`): **exit 0, peak 16.9 GB,
`mojo_selfhost` produced** (21 MB). Memslot queue waited behind 11
ahead at 88/96 GB before admission; no second build was taken
(sole-build rule).

Probes on that binary are **DIFFERENT (rc=1 crashes)**, deterministically
(repeated plain and under memslot gb8, same diff counts):
`17_str_repr_bool_none DIFFERENT (1796 diff lines)`, stderr
`TypeError: object of type 'int' has no len()`;
`19_repr_containers DIFFERENT (2369)`, same TypeError;
`20_tuple_repr DIFFERENT (2345)`, stderr
`AttributeError: value_ctype` in `GimpleGen_gen_mo...`. No self-hosted
`.ci` is produced (reference `.ci` kinds counts 1/2/4 stand; the
self-hosted side never writes one). Done-when
(`SELFHOST_OUT=<abs-out> python3 test_gir_selfhost_worklist_part4.py`,
memslot gb8): FAIL exit 1 on the 17 verdict, same three crashes in
the report. Minimal repro: trivial `print(1)` — binary
`--dump-full` crashes rc=1 `AttributeError: _fwg_children` in
`GimpleGen_gen_module +140` (DIFFERENT, 1447 diff lines), while the
reference dump of the same program is clean. So this is a general
compiled-compiler crash on the merged tree, not a strings/17-20
kinds verdict.

Reconciliation with a20n470's identical claim: production tree here
(`f1e74b1f8` + the interim doc commit `3071d2b81`) is identical to
`c9de66bc4` (`git diff c9de66bc4..f1e74b1f8` = 2 doc files only), but
`c9de66bc4` is a merge whose lane parent `91944e3ef` (a20n470's
measured tree: base `63123f506` + `ac0b60267` + `126e6bd29`) differs
from the merge result by the master-side range `63123f506..7b60d3190`
(92 files, 6489 insertions). The identical verdict was measured on
the lane tree, not re-measured on the merged tree; the merged tree
crashes. No contradiction in the lane measurement is claimed — the
regression arrived with the master side of the merge.

Locus, named precisely (first crash): `418c53a7e` (own-module global
bool, master-side in `63123f506..7b60d3190`; the ONLY `_fwg_children`
addition in that range per `git diff`) added
`_gmp_seed_own_global_bools` in
`mojo/backend_gimple/module_gen.py`. Its nested closure `_walk_b`
accesses the imported module attribute directly —
`for _child in _gex_ogb._fwg_children(_node):` (`:18691`, import at
`:18660`) — and the compiled binary raises
`AttributeError: _fwg_children` there (via `gen_module_impl`'s call
at `:30176`). The compiled-safe precedent in the same file is the
dict-read twin (`_gmp_seed_global_dict_read_records`, landed
`4766b6f51`, pre-`63123f506`): it pre-binds
`_gex_gdr_children = _gex_gdr._fwg_children` at `:18535` BEFORE
defining its walk closure and calls the bound local inside it
(`:18583`); that binary ran at `63123f506` (a20n460's probes wrote
`.ci`). Reference side of the new locus is green:
`test_codegen_own_global_bool_print.py` PASS 16 shapes (memslot gb8,
peak 0.2 GB) this round. The `17`/`19` `int has no len()` and `20`
`value_ctype` crashes are downstream/second compiled loci on the
same merged tree (different shapes reach gen_module differently);
they are recorded verbatim above, not attributed beyond the
`_fwg_children` frame evidence.

Exact next steps (owning lane — this lane is bugs/focus-only and its
sole gb30 build is spent, so no fix or rebuild here): (1) pre-bind
`_fw_children = _gex_ogb._fwg_children` before `_walk_b` in
`_gmp_seed_own_global_bools` and call the local in the closure,
mirroring `:18535`; re-run the own-global-bool pin + `test_gimple.py`
(529/0 baseline) on the reference. (2) One fresh sole gb30 build
from that tree; trivial `print(1)` probe must be `identical` first
(cheap discriminator), then strings/17, 19, 20 all `identical` with
`mojo_repr_list_kinds (` counts 1/2/4; if `int has no len()` /
`value_ctype` survive, bisect `63123f506..7b60d3190` on the owning
lane, one gb30 per step. (3) Done-when
`SELFHOST_OUT=<out> python3 test_gir_selfhost_worklist_part4.py`
PASS, and only then the deletion sequence: delete this doc, drop
its `bugs/hard/README.md` row and its token in the parent
`GIR_selfhost_worklist.md` SPLIT line, rewrite inbound citations
(incl. `bugs/focus/CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`)
to name the bug and the closing commit, `--ratchet` zero-NEW.
Verdict: **partial** (ancestry + reference half + build-green
measurement landed; binary clause blocked by the merged-tree
compiled crash above). This doc must not be deleted on a green
build alone. No production code touched this round.

## Status (2026-12-15, a20n510: walls ancestry-checked on master `8477112a7` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n510-gir-selfhost-worklist-part4`, branch
`work/a20n510-gir-selfhost-worklist-part4`, HEAD `8477112a7`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because both briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0), and the same range on lane a20n493's
  branch is empty. Lane a20n493's tip beyond `85bff83a3`:
  `git log 85bff83a3..work/a20n493-gir-selfhost-compiled-output-d`
  is empty — the tip IS `85bff83a3` exactly, an ancestor of
  master with 0 unique commits vs master. The wall STANDS
  unaddressed; a master gb30 build on this base would be
  expected to die at the same gcc stage before any probe,
  exactly as a20n499's did.
- int-len fixed4 binary verdict: loci 1-4 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`; also `126e6bd29` `_is_instance`
  and `ac0b60267` ctor), but the fixed4 REBUILD verdict is
  still OWED, measured by reading only (sibling tree and
  processes untouched beyond ps/log identification, never
  killed or waited on): the build is still LIVE in memslot
  (label `a20n493-build-fixed4`; ps tree bash 35565 /
  memslot 35578 / memcap 48282 / `selfhost_probe.py build`
  48284, with gcc 69376 / `cc1` 69377 still compiling
  `fire.ci` at ~100% CPU at the re-check), its out dir
  `build/selfhost-a20n493-fixed4/` is still empty, and its
  build log is still 2 lines (memslot wait + memcap header,
  no binary, no verdict). Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
probe verdict remains a20n487's second entry above (build
GREEN on `f1e74b1f8` but probes DIFFERENT crashes,
1796/2369/2345 diff lines); no `identical` claim is made
here, and ancestry alone is not a binary verdict for this
base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n510-*`): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.9 GB, exit 0); `test_gimple_list_repr_precedence.py`
PASS (peak 0.0 GB); `test_rowless_list_repr.py` PASS
(peak 0.2 GB); `test_ptr_registry.py --group kinds_table`
4/4 PASS (peak 0.6 GB); and `test_gir_selfhost_worklist_part4.py`
with `SELFHOST_OUT` unset FAILS (exit 1, peak 0.0 GB) by
design. Ratchet before this edit: `python3
tools/dangling_doc_refs.py --ratchet` rc=0 (539
`bugs/`-prefixed across 130 files, 90 bare across 46 files,
all at or below baseline); re-run after. No production code
touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first): (1) an emit_loops
x13 fix landed on master AND the int-len fixed-rebuild
(fixed4 or successor) binary verdict recorded on a master
tree; (2) one sole gb30 fleet-form build from that tree,
absolute out dir, no nested memcap / sibling / CAS binary,
no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (3) trivial `print(1)` probe `identical` first,
then probes strings/17, 19, 20 all `identical` (required,
not merely build-green) with `mojo_repr_list_kinds (`
counts 1/2/4, plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`
and `:1092`, verified live this round) to name the bug and
the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (checked this
round). This doc must not be deleted on reference-path
results alone.

## Status (2026-12-15, a20n515: walls ancestry-checked on master `d8a6abdd3` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n515-gir-selfhost-worklist-part4`, branch
`work/a20n515-gir-selfhost-worklist-part4`, HEAD `d8a6abdd3`
(== master at round start and at the pre-decision re-check;
`d8a6abdd3` is the a20n514 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because both briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check).
  Lane a20n493's tip beyond `85bff83a3`:
  `work/a20n493-gir-selfhost-compiled-output-d` resolves to
  `85bff83a32fb0f3932db5acb9ca5b6fd4332769f` exactly and
  `git log 85bff83a3..work/a20n493-gir-selfhost-compiled-output-d`
  is empty (count 0); `85bff83a3` is an ancestor of master.
  (The one emit_loops commit in `n493..master`,
  `770d216fc`, is an ancestor of `b44d5772e`, so it predates
  the measured wall.) The wall STANDS unaddressed.
- int-len fixed4 binary verdict: loci 1-4 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`,
  `38352a9bb`, `576045936`, `85bff83a3`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), but the fixed4
  REBUILD verdict is still OWED, measured by reading only
  (sibling tree and processes untouched beyond ps/log
  identification, never touched, waited on, or killed):
  the build is still LIVE in memslot (label
  `a20n493-build-fixed4`; ps tree at the pre-decision
  re-check bash 35565 (47:48) / memslot 35578 / memcap
  48282 / `selfhost_probe.py build` 48284, with gcc 69376 /
  `cc1` 69377 still compiling `fire.ci` at 99.7% CPU,
  elapsed 21:20), its out dir
  `build/selfhost-a20n493-fixed4/` in the a20n493 worktree
  is still empty, and its build log is still 2 lines
  (memslot wait + memcap header, no binary, no verdict).
  Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned: both walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
probe verdict remains a20n487's second entry above (build
GREEN on `f1e74b1f8` but probes DIFFERENT crashes,
1796/2369/2345 diff lines); no `identical` claim is made
here, and ancestry alone is not a binary verdict for this
base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n515-*`): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.8 GB, exit 0); `test_gimple_list_repr_precedence.py`
PASS (peak 0.0 GB); `test_rowless_list_repr.py` PASS
(peak 0.2 GB); `test_ptr_registry.py --group kinds_table`
4/4 PASS (peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first): (1) an emit_loops
x13 fix landed on master AND the int-len fixed-rebuild
(fixed4 or successor) binary verdict recorded on a master
tree; (2) one sole gb30 fleet-form build from that tree,
absolute out dir, no nested memcap / sibling / CAS binary,
no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (3) trivial `print(1)` probe `identical` first,
then probes strings/17, 19, 20 all `identical` (required,
not merely build-green) with `mojo_repr_list_kinds (`
counts 1/2/4, plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092` and `:1215`, verified live this round) to name the
bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (checked this
round). This doc must not be deleted on reference-path
results alone.

## Status (2026-12-15, a20n520: walls ancestry-checked on master `f4ada0dac` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n520-gir-selfhost-worklist-part4`, branch
`work/a20n520-gir-selfhost-worklist-part4`, HEAD `f4ada0dac`
(== master at round start and at the pre-decision re-check;
`f4ada0dac` is the a20n519 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check),
  and the same range on lane a20n493's branch is empty.
  Lane a20n493's tip beyond `85bff83a3`:
  `work/a20n493-gir-selfhost-compiled-output-d` resolves to
  `85bff83a32fb0f3932db5acb9ca5b6fd4332769f` exactly and
  `git log 85bff83a3..work/a20n493-gir-selfhost-compiled-output-d`
  is empty (count 0); `85bff83a3` is an ancestor of master.
  The wall STANDS unaddressed.
- int-len fixed4 binary verdict: loci 1-4 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`,
  `38352a9bb`, `576045936`, `85bff83a3`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor). New since a20n515:
  the fixed4 BUILD finished rc0 in the sibling lane during
  the a20n519 round (peak 17.3 GB, `mojo_selfhost` present),
  but its corpus PROBE verdict is still owed/recorded by
  the a20n493 owner lane — measured here by git reads of
  the branch tip only (sibling tree and processes untouched,
  never touched, waited on, or killed): the tip doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md` at
  `85bff83a3`) carries no follow-on verdict Status (its last
  entry is the pre-code census; locus commits 1-4 touched no
  doc), and the a20n519 entry in
  `CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`
  (:1278-1305) records the corpus probe as then live and
  still owed. Not a master-tree verdict; not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
probe verdict remains a20n487's second entry above (build
GREEN on `f1e74b1f8` but probes DIFFERENT crashes,
1796/2369/2345 diff lines); no `identical` claim is made
here, and ancestry alone is not a binary verdict for this
base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n520-*`): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.8 GB, exit 0); `test_gimple_list_repr_precedence.py`
PASS (peak 0.0 GB); `test_rowless_list_repr.py` PASS
(peak 0.2 GB); `test_ptr_registry.py --group kinds_table`
4/4 PASS (peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first): (1) an emit_loops
x13 fix landed on master AND the int-len fixed-rebuild
corpus-probe verdict (fixed4 or successor) recorded on a
master tree; (2) one sole gb30 fleet-form build from that
tree, absolute out dir, no nested memcap / sibling / CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (3) trivial `print(1)` probe `identical` first,
then probes strings/17, 19, 20 all `identical` (required,
not merely build-green) with `mojo_repr_list_kinds (`
counts 1/2/4, plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215` and `:1348`, verified live this round)
to name the bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (checked this
round). This doc must not be deleted on reference-path
results alone.

## Status (2026-12-15, a20n526: walls ancestry-checked on master `932c333eb` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n526-gir-selfhost-worklist-part4`, branch
`work/a20n526-gir-selfhost-worklist-part4`, HEAD `932c333eb`
(== master at round start and at the pre-decision re-check;
`932c333eb` is the a20n525 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check),
  and the same range on lane a20n493's branch is empty
  (count 0). Lane a20n493's tip has moved since a20n520:
  `work/a20n493-gir-selfhost-compiled-output-d` resolves to
  `f33b2f55b2fe5560fd2124d83bb328f854ba5fa7` exactly (locus5,
  `_infer_param_types` presence reads), which IS an ancestor
  of master landed via parent interim `2f5f7fa28`; `git log
  f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d`
  is empty (count 0, no follow-ons) and the branch has 0
  unique commits vs master. Locus5 touches no `emit_loops.py`
  (see the empty ranges above). The wall STANDS unaddressed.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`,
  `38352a9bb`, `576045936`, `85bff83a3`, `f33b2f55b`; also
  `126e6bd29` `_is_instance` and `ac0b60267` ctor), but the
  fixed5 corpus-probe verdict is still OWED — measured here
  by read-only git only (sibling tree and processes
  untouched, never touched, waited on, or killed): the only
  `fixed5` commit on master is the interim land `2f5f7fa28`
  whose message records the lane as continuing with fixed5
  building, `git log 2f5f7fa28..master` on the a20n493 doc
  (`the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md`) is empty, the
  tip doc at `f33b2f55b` carries no follow-on verdict Status
  (its last entry is the pre-code census; locus commits 1-5
  touched no doc), and there are 0 commits beyond `f33b2f55b`
  on the a20n493 branch. No binary verdict commit exists in
  git. Not a master-tree verdict; not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
probe verdict remains a20n487's second entry above (build
GREEN on `f1e74b1f8` but probes DIFFERENT crashes,
1796/2369/2345 diff lines); no `identical` claim is made
here, and ancestry alone is not a binary verdict for this
base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n526-*`): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.8 GB, exit 0); `test_gimple_list_repr_precedence.py`
PASS (peak 0.0 GB); `test_rowless_list_repr.py` PASS
(peak 0.2 GB); `test_ptr_registry.py --group kinds_table`
4/4 PASS (peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first): (1) an emit_loops
x13 fix landed on master AND the int-len fixed-rebuild
corpus-probe verdict (fixed5 or successor) recorded on a
master tree; (2) one sole gb30 fleet-form build from that
tree, absolute out dir, no nested memcap / sibling / CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (3) trivial `print(1)` probe `identical` first,
then probes strings/17, 19, 20 all `identical` (required,
not merely build-green) with `mojo_repr_list_kinds (`
counts 1/2/4, plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348` and `:1474`, verified live this
round) to name the bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (checked this
round). This doc must not be deleted on reference-path
results alone.

## Status (2026-12-15, a20n531: walls ancestry-checked on master `487c56c6c` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n531-gir-selfhost-worklist-part4`, branch
`work/a20n531-gir-selfhost-worklist-part4`, HEAD `487c56c6c`
(== master at round start and at the pre-decision re-check;
`487c56c6c` is the a20n530 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check),
  and the same range on lane a20n493's branch is empty
  (count 0). Lane a20n493's tip has not moved since a20n526:
  `work/a20n493-gir-selfhost-compiled-output-d` resolves to
  `f33b2f55b2fe5560fd2124d83bb328f854ba5fa7` exactly (locus5,
  `_infer_param_types` presence reads), which IS an ancestor
  of master landed via parent interim `2f5f7fa28`; `git log
  f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d`
  is empty (count 0, no follow-ons) and the branch has 0
  unique commits vs master. Locus5 touches no `emit_loops.py`
  (see the empty ranges above). (The one emit_loops commit
  in `n493..master`, `770d216fc`, is an ancestor of
  `b44d5772e`, so it predates the measured wall.) The wall
  STANDS unaddressed.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`,
  `38352a9bb`, `576045936`, `85bff83a3`, `f33b2f55b`; also
  `126e6bd29` `_is_instance` and `ac0b60267` ctor), but the
  fixed5 corpus-probe verdict is still OWED — measured here
  by read-only git only (sibling tree and processes
  untouched, never touched, waited on, or killed): the only
  `fixed5` build commit on master is still the interim land
  `2f5f7fa28` whose message records the lane as continuing
  with fixed5 building (the other `--grep=fixed5` hits are
  sibling lanes' Status entries recording the verdict as
  owed, not a verdict), `git log 2f5f7fa28..master` on the
  a20n493 doc (the fresh-operand free census (commit history, 2026-12-08))
  is empty, the tip doc at `f33b2f55b` carries no follow-on
  verdict Status (its last Status is the pre-code census,
  base `6181c3fbf`; locus commits 1-5 touched no doc; the
  tip doc contains 0 `fixed5` mentions), and there are 0
  commits beyond `f33b2f55b` on the a20n493 branch. No binary
  verdict commit exists in git. Not a master-tree verdict;
  not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
probe verdict remains a20n487's second entry above (build
GREEN on `f1e74b1f8` but probes DIFFERENT crashes,
1796/2369/2345 diff lines); no `identical` claim is made
here, and ancestry alone is not a binary verdict for this
base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n531-*`): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.8 GB, exit 0); `test_gimple_list_repr_precedence.py`
PASS (peak 0.1 GB); `test_rowless_list_repr.py` PASS
(peak 0.2 GB); `test_ptr_registry.py --group kinds_table`
4/4 PASS (peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first): (1) an emit_loops
x13 fix landed on master AND the int-len fixed-rebuild
corpus-probe verdict (fixed5 or successor) recorded on a
master tree; (2) one sole gb30 fleet-form build from that
tree, absolute out dir, no nested memcap / sibling / CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (3) trivial `print(1)` probe `identical` first,
then probes strings/17, 19, 20 all `identical` (required,
not merely build-green) with `mojo_repr_list_kinds (`
counts 1/2/4, plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474` and `:1598`, verified live
this round) to name the bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (checked this
round). This doc must not be deleted on reference-path
results alone.

## Status (2026-12-15, a20n536: walls ancestry-checked on master `04a984170` and stand — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n536-gir-selfhost-worklist-part4`, branch
`work/a20n536-gir-selfhost-worklist-part4`, HEAD `04a984170`
(== master at round start and at the pre-decision re-check;
`04a984170` is the a20n535 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check),
  and the same range on lane a20n493's branch is empty
  (count 0). Lane a20n493's tip has not moved since a20n531:
  `work/a20n493-gir-selfhost-compiled-output-d` resolves to
  `f33b2f55b2fe5560fd2124d83bb328f854ba5fa7` exactly (locus5,
  `_infer_param_types` presence reads), which IS an ancestor
  of master landed via parent interim `2f5f7fa28`; `git log
  f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d`
  is empty (count 0, no follow-ons) and the branch has 0
  unique commits vs master. Locus5 touches no `emit_loops.py`
  (see the empty ranges above). (The one emit_loops commit
  in `n493..master`, `770d216fc`, is an ancestor of
  `b44d5772e`, so it predates the measured wall.) The wall
  STANDS unaddressed.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`,
  `38352a9bb`, `576045936`, `85bff83a3`, `f33b2f55b`; also
  `126e6bd29` `_is_instance` and `ac0b60267` ctor), but the
  fixed5 corpus-probe verdict is still OWED — measured here
  by read-only git only (sibling tree and processes
  untouched, never touched, waited on, or killed): the only
  `fixed5` build commit on master is still the interim land
  `2f5f7fa28` whose message records the lane as continuing
  with fixed5 building (the other `--grep=fixed5` hits are
  sibling lanes' Status entries recording the verdict as
  owed, not a verdict), `git log 2f5f7fa28..master` on the
  a20n493 doc (the fresh-operand free census (commit history, 2026-12-08))
  is empty (count 0), the tip doc at `f33b2f55b` carries no
  follow-on verdict Status (its last Status is the pre-code
  census, base `6181c3fbf`; locus commits 1-5 touched no doc;
  the tip doc contains 0 `fixed5` mentions), and there are 0
  commits beyond `f33b2f55b` on the a20n493 branch. No binary
  verdict commit exists in git. Not a master-tree verdict;
  not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
probe verdict remains a20n487's second entry above (build
GREEN on `f1e74b1f8` but probes DIFFERENT crashes,
1796/2369/2345 diff lines); no `identical` claim is made
here, and ancestry alone is not a binary verdict for this
base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n536-*`): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.9 GB, exit 0); `test_gimple_list_repr_precedence.py`
PASS (peak 0.1 GB); `test_rowless_list_repr.py` PASS
(peak 0.2 GB); `test_ptr_registry.py --group kinds_table`
4/4 PASS (peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first): (1) an emit_loops
x13 fix landed on master AND the int-len fixed-rebuild
corpus-probe verdict (fixed5 or successor) recorded on a
master tree; (2) one sole gb30 fleet-form build from that
tree, absolute out dir, no nested memcap / sibling / CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (3) trivial `print(1)` probe `identical` first,
then probes strings/17, 19, 20 all `identical` (required,
not merely build-green) with `mojo_repr_list_kinds (`
counts 1/2/4, plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598` and `:1725`,
verified live this round) to name the bug and the closing
commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (checked this
round). This doc must not be deleted on reference-path
results alone.

## Status (2026-12-15, a20n541: walls ancestry-checked on master `aac015a58` and stand at re-check `d3d73fdf1` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n541-gir-selfhost-worklist-part4`, branch
`work/a20n541-gir-selfhost-worklist-part4`, HEAD `aac015a58`
(== master at round start, the a20n540 land; master moved
during the round to `d3d73fdf1`, the a20n467 land, and the
walls were re-checked against that tree immediately before
the build decision — they stand there too). Verdict:
**partial** (ancestry + fresh reference evidence; binary
clause not taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check
  against `d3d73fdf1`), and the same range on lane a20n493's
  branch is empty (count 0). Lane a20n493's tip has not moved
  since a20n536: `work/a20n493-gir-selfhost-compiled-output-d`
  resolves to `f33b2f55b2fe5560fd2124d83bb328f854ba5fa7`
  exactly (locus5, `_infer_param_types` presence reads),
  which IS an ancestor of master landed via parent interim
  `2f5f7fa28`; `git log
  f33b2f55b..work/a20n493-gir-selfhost-compiled-output-d`
  is empty (count 0, no follow-ons) and the branch has 0
  unique commits vs master. Locus5 touches no `emit_loops.py`
  (see the empty ranges above). (The one emit_loops commit
  in `n493..master`, `770d216fc`, is an ancestor of
  `b44d5772e`, so it predates the measured wall.) The wall
  STANDS unaddressed.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`,
  `38352a9bb`, `576045936`, `85bff83a3`, `f33b2f55b`; also
  `126e6bd29` `_is_instance` and `ac0b60267` ctor), but the
  fixed5 corpus-probe verdict is still OWED — measured here
  by read-only git only (sibling tree and processes
  untouched, never touched, waited on, or killed): the only
  `fixed5` build commit on master is still the interim land
  `2f5f7fa28` whose message records the lane as continuing
  with fixed5 building (the other `--grep=fixed5` hits are
  sibling lanes' Status entries recording the verdict as
  owed, not a verdict), `git log 2f5f7fa28..master` on the
  a20n493 doc (the fresh-operand free census (commit history, 2026-12-08))
  is empty (count 0), the tip doc at `f33b2f55b` carries no
  follow-on verdict Status (its last Status is the pre-code
  census, base `6181c3fbf`; locus commits 1-5 touched no doc;
  the tip doc contains 0 `fixed5` mentions), and there are 0
  commits beyond `f33b2f55b` on the a20n493 branch. No binary
  verdict commit exists in git. Not a master-tree verdict;
  not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
probe verdict remains a20n487's second entry above (build
GREEN on `f1e74b1f8` but probes DIFFERENT crashes,
1796/2369/2345 diff lines); no `identical` claim is made
here, and ancestry alone is not a binary verdict for this
base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n541-*`): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.9 GB, exit 0); `test_gimple_list_repr_precedence.py`
PASS (peak 0.0 GB); `test_rowless_list_repr.py` PASS
(peak 0.2 GB); `test_ptr_registry.py --group kinds_table`
4/4 PASS (peak 0.5 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first): (1) an emit_loops
x13 fix landed on master AND the int-len fixed-rebuild
corpus-probe verdict (fixed5 or successor) recorded on a
master tree; (2) one sole gb30 fleet-form build from that
tree, absolute out dir, no nested memcap / sibling / CAS
binary, no `--no-cache`: `python3 tools/memslot.py --gb 30
--minutes 240 -- python3 tools/selfhost_probe.py build
<abs-out>`; (3) trivial `print(1)` probe `identical` first,
then probes strings/17, 19, 20 all `identical` (required,
not merely build-green) with `mojo_repr_list_kinds (`
counts 1/2/4, plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725` and
`:1854`, verified live this round) to name the bug and the
closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (checked this
round). This doc must not be deleted on reference-path
results alone.

## Status (2026-12-15, a20n547: walls ancestry-checked on master `a992e907e` and stand at re-check `d45a49a60` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n547-gir-selfhost-worklist-part4`, branch
`work/a20n547-gir-selfhost-worklist-part4`, HEAD `a992e907e`
(== master at round start; master moved during the round to
`d45a49a60`, and the walls were re-checked against that tree
immediately before the build decision — they stand there
too). Verdict: **partial** (ancestry + fresh reference
evidence; binary clause not taken because the briefed walls
stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check
  against `d45a49a60`), and the same range on successor lane
  a20n542's branch is empty (count 0).
  `work/a20n542-gir-selfhost-compiled-output-d` resolves to
  `ca1272479f166f73064014ec8c147a331d00bf7a` exactly (the
  a20n493 final-Status land, doc-only) with 0 unique commits
  vs master and no emit_loops commit or verdict at its tip;
  its worktree shows uncommitted changes only at read time
  (read-only `git status`, sibling tree untouched). The wall
  STANDS unaddressed on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is now RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86 identical of 314 (296-program pydiff corpus;
  the land subject reads `86/296 recount`), with remainders
  BinOp-left-drop rc0 diffs, tsolve q4 SIGSEGV and
  subscriptable/unpack families, now owned by successor lane
  a20n542. Strings/17, 19, 20 read `identical` on fixed5 at
  base `6181c3fbf`, but that doc's own disposition records
  the emit_loops wall as absent at that base and gating
  current master — not a master-tree verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n547-*`): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.9 GB, exit 0); `test_gimple_list_repr_precedence.py`
PASS (peak 0.0 GB); `test_rowless_list_repr.py` PASS
(peak 0.2 GB); `test_ptr_registry.py --group kinds_table`
4/4 PASS (peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`
and `:1995`, verified live this round) to name the bug and
the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n553: walls ancestry-checked on master `3b0f187a7` and stand at re-check `696b98e41` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n553-gir-selfhost-worklist-part4`, branch
`work/a20n553-gir-selfhost-worklist-part4`, HEAD `3b0f187a7`
(== master at round start; master moved during the round to
`696b98e41`, the a20n551 land, and the walls were re-checked
against that tree immediately before the build decision —
they stand there too). Verdict: **partial** (ancestry +
fresh reference evidence; binary clause not taken because
the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check
  against `696b98e41`), and the same range on successor lane
  a20n542's branch is empty (count 0).
  `work/a20n542-gir-selfhost-compiled-output-d` resolves to
  `ca1272479f166f73064014ec8c147a331d00bf7a` exactly (the
  a20n493 final-Status land, doc-only) with 0 commits beyond
  `ca1272479`, 0 unique commits vs master and no emit_loops
  commit or verdict at its tip (read-only git only; sibling
  tree and processes untouched). The wall STANDS unaddressed
  on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86/296 in the `ca1272479` land subject (86/314 in
  `b691a7ea9`'s message/doc text; 296-program pydiff corpus),
  with remainders BinOp-left-drop rc0 diffs, tsolve q4
  SIGSEGV and subscriptable/unpack families, now owned by
  successor lane a20n542. No successor verdict commit exists:
  `git log ca1272479..master` on the compiled-output doc is
  empty (count 0) and a20n542 has 0 commits beyond
  `ca1272479`. Strings/17, 19, 20 read `identical` on fixed5
  at base `6181c3fbf`, but that doc's own disposition records
  the emit_loops wall as absent at that base and gating
  current master — not a master-tree verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n553-*`): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.9 GB, exit 0); `test_gimple_list_repr_precedence.py`
PASS (peak 0.0 GB); `test_rowless_list_repr.py` PASS
(peak 0.2 GB); `test_ptr_registry.py --group kinds_table`
4/4 PASS (peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995` and `:2132`, verified live this round) to name the
bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n558: walls ancestry-checked on master `f05cb699a` and stand at pre-decision re-check — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n558-gir-selfhost-worklist-part4`, branch
`work/a20n558-gir-selfhost-worklist-part4`, HEAD `f05cb699a`
(== master at round start and at the pre-decision re-check;
`f05cb699a` is the a20n555 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check
  against `f05cb699a`), and the same range on successor lane
  a20n542's branch is empty (count 0).
  `work/a20n542-gir-selfhost-compiled-output-d` resolves to
  `ca1272479f166f73064014ec8c147a331d00bf7a` exactly (the
  a20n493 final-Status land, doc-only) with 0 commits beyond
  `ca1272479`, 0 unique commits vs master (`master..a20n542`
  empty) and no emit_loops commit or verdict at its tip
  (read-only git only; sibling tree and processes untouched).
  The wall STANDS unaddressed on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86/296 in the `ca1272479` land subject (86/314 in
  `b691a7ea9`'s message/doc text; 296-program pydiff corpus),
  with remainders BinOp-left-drop rc0 diffs, tsolve q4
  SIGSEGV and subscriptable/unpack families, now owned by
  successor lane a20n542. No successor verdict commit exists:
  `git log ca1272479..master` on the compiled-output doc is
  empty (count 0) and a20n542 has 0 commits beyond
  `ca1272479`. Strings/17, 19, 20 read `identical` on fixed5
  at base `6181c3fbf`, but that doc's own disposition records
  the emit_loops wall as absent at that base and gating
  current master — not a master-tree verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n558-*`): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.6 GB, exit 0); `test_gimple_list_repr_precedence.py`
PASS (peak 0.0 GB); `test_rowless_list_repr.py` PASS
(peak 0.2 GB); `test_ptr_registry.py --group kinds_table`
4/4 PASS (peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995` and `:2132`, verified live this round) to name the
bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n563: walls ancestry-checked on master `e2ede796b` and stand at pre-decision re-check `19a8ce8e3` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n563-gir-selfhost-worklist-part4`, branch
`work/a20n563-gir-selfhost-worklist-part4`, HEAD `e2ede796b`
(== master at round start; master moved during the round to
`19a8ce8e3`, the a20n542 interim land, and the walls were
re-checked against that tree immediately before the build
decision — they stand there too). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check
  against `19a8ce8e3`), and the same range on successor lane
  a20n542's branch is empty (count 0).
  `work/a20n542-gir-selfhost-compiled-output-d` moved during
  the round from `ca1272479` to
  `d61a6751a0c917e90b3a9acaae6cc0956028edf0` (1 commit beyond
  `ca1272479`, code-only factory-result/emit_calls-infra-stmts
  regression loci, landed on master as interim `19a8ce8e3`);
  it touches no `emit_loops.py` and carries no emit_loops fix
  or corpus verdict (read-only git only; sibling tree and
  processes untouched). The wall STANDS unaddressed on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86/296 in the `ca1272479` land subject (86/314 in
  `b691a7ea9`'s message/doc text; 296-program pydiff corpus),
  with remainders BinOp-left-drop rc0 diffs, tsolve q4
  SIGSEGV and subscriptable/unpack families, now owned by
  successor lane a20n542. No successor verdict commit exists:
  `git log ca1272479..master` on the compiled-output doc is
  empty (count 0), and a20n542's one new commit `d61a6751a`
  records test_gimple/compile_stdlib only, no corpus-probe
  verdict. Strings/17, 19, 20 read `identical` on fixed5
  at base `6181c3fbf`, but that doc's own disposition records
  the emit_loops wall as absent at that base and gating
  current master — not a master-tree verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check against `19a8ce8e3`).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n563-*`): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.8 GB, exit 0); `test_gimple_list_repr_precedence.py`
PASS (peak 0.0 GB); `test_rowless_list_repr.py` PASS
(peak 0.2 GB); `test_ptr_registry.py --group kinds_table`
4/4 PASS (peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995`, `:2132` and `:2271`, verified live this round) to name the
bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n568: walls ancestry-checked on master `41213fef9` and stand at pre-decision re-check — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n568-gir-selfhost-worklist-part4`, branch
`work/a20n568-gir-selfhost-worklist-part4`, HEAD `41213fef9`
(== master at round start and at the pre-decision re-check;
`41213fef9` is the a20n565 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check
  against `41213fef9`), and the same range on successor lane
  a20n542's branch is empty (count 0).
  `work/a20n542-gir-selfhost-compiled-output-d` has moved
  since a20n563: it now resolves to
  `0eb929bdb54bd28a5b6491150914d00965434135` exactly (1 commit
  beyond `d61a6751a`, the doc-delete close `0eb929bdb` fixed
  by `d61a6751a`; the `ca1272479..n542` commits are exactly
  `d61a6751a` code-only plus `0eb929bdb` doc-only), with 0
  commits beyond `0eb929bdb`, 0 unique commits vs master
  (`master..a20n542` empty), `0eb929bdb` an ancestor of
  master, and no emit_loops commit or verdict at its tip
  (read-only git only; sibling tree and processes untouched).
  The wall STANDS unaddressed on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86/296 in the `ca1272479` land subject (86/314 in
  `b691a7ea9`'s message/doc text; 296-program pydiff corpus),
  with remainders BinOp-left-drop rc0 diffs, tsolve q4
  SIGSEGV and subscriptable/unpack families, now owned by
  successor lane a20n542. No successor verdict commit exists:
  `git log ca1272479..master` on the compiled-output doc is
  empty (count 0), the same range on a20n542 is empty
  (count 0), and a20n542 has 0 commits beyond `0eb929bdb`.
  Strings/17, 19, 20 read `identical` on fixed5 at base
  `6181c3fbf`, but that doc's own disposition records the
  emit_loops wall as absent at that base and gating current
  master — not a master-tree verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n568-*`): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.9 GB, exit 0); `test_gimple_list_repr_precedence.py`
PASS (peak 0.0 GB); `test_rowless_list_repr.py` PASS
(peak 0.2 GB); `test_ptr_registry.py --group kinds_table`
4/4 PASS (peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995`, `:2132`, `:2271` and `:2421`, verified live this
round) to name the bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n573: walls ancestry-checked on master `d037dfabc`/`ac905676b` and stand at pre-decision re-check — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n573-gir-selfhost-worklist-part4`, branch
`work/a20n573-gir-selfhost-worklist-part4`, HEAD `d037dfabc`
(== master at round start; master moved during the round to
`ac905676b`, the a20n572 land — a doc-only
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`
change, 1 file — and the walls were re-checked against that
tree immediately before the build decision; they stand
there too). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check
  against `ac905676b`), and the same range on successor lane
  a20n542's branch is empty (count 0).
  `work/a20n542-gir-selfhost-compiled-output-d` still resolves
  to `0eb929bdb54bd28a5b6491150914d00965434135` exactly (the
  doc-delete close fixed by `d61a6751a`; both landed and
  ancestors of master), with 0 commits beyond `0eb929bdb`,
  0 unique commits vs master (`master..a20n542` empty), and
  no emit_loops commit or follow-on verdict at its tip
  (read-only git only; sibling tree and processes untouched).
  The wall STANDS unaddressed on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86/296 in the `ca1272479` land subject (86/314 in
  `b691a7ea9`'s message/doc text; 296-program pydiff corpus),
  with remainders BinOp-left-drop rc0 diffs, tsolve q4
  SIGSEGV and subscriptable/unpack families, now owned by
  successor lane a20n542. No successor verdict commit exists:
  `git log ca1272479..master` on the compiled-output doc is
  empty (count 0) even against `ac905676b`, the
  `ca1272479..a20n542` commits are exactly `d61a6751a`
  code-only plus `0eb929bdb` doc-only (touching no
  emit_loops file, no corpus verdict), and a20n542 has 0
  commits beyond `0eb929bdb`. Strings/17, 19, 20 read
  `identical` on fixed5 at base `6181c3fbf`, but that doc's
  own disposition records the emit_loops wall as absent at
  that base and gating current master — not a master-tree
  verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check against `ac905676b`).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n573-*`, at `d037dfabc`;
the mid-round master move `ac905676b` touches only the
CODEGEN stage2 doc, no compiled path): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.8 GB, exit 0); `test_gimple_list_repr_precedence.py`
PASS (peak 0.0 GB); `test_rowless_list_repr.py` PASS
(peak 0.2 GB); `test_ptr_registry.py --group kinds_table`
4/4 PASS (peak 0.5 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995`, `:2132`, `:2271`, `:2421` and `:2579` verified live
on this tree, plus `:2735` verified live on master
`ac905676b`) to name the bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n578: walls ancestry-checked on master `f5df18eb2` and stand at pre-decision re-check `49e0376f6` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n578-gir-selfhost-worklist-part4`, branch
`work/a20n578-gir-selfhost-worklist-part4`, HEAD `f5df18eb2`
(== master at round start; master moved during the round to
`49e0376f6`, the a20n575 land — a doc-only
`bugs/focus/GIR_selfhost_worklist.md` change, 1 file — and the
walls were re-checked against that tree immediately before the
build decision; they stand there too). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check
  against `49e0376f6`), and the same range on successor lane
  a20n542's branch is empty (count 0).
  `work/a20n542-gir-selfhost-compiled-output-d` still resolves
  to `0eb929bdb54bd28a5b6491150914d00965434135` exactly (the
  doc-delete close fixed by `d61a6751a`; both landed and
  ancestors of master), with 0 commits beyond `0eb929bdb`,
  0 unique commits vs master (`master..a20n542` empty), the
  `ca1272479..a20n542` commits exactly `d61a6751a` code-only
  plus `0eb929bdb` doc-only, and no emit_loops commit or
  follow-on verdict at its tip (read-only git only; sibling
  tree and processes untouched). The wall STANDS unaddressed
  on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86/296 in the `ca1272479` land subject (86/314 in
  `b691a7ea9`'s message/doc text; 296-program pydiff corpus),
  with remainders BinOp-left-drop rc0 diffs, tsolve q4
  SIGSEGV and subscriptable/unpack families, now owned by
  successor lane a20n542. No successor verdict commit exists:
  `git log ca1272479..master` on the compiled-output doc is
  empty (count 0) even against `49e0376f6`, the same range
  from `0eb929bdb..master` is empty (count 0), and a20n542
  has 0 commits beyond `0eb929bdb`. Strings/17, 19, 20 read
  `identical` on fixed5 at base `6181c3fbf`, but that doc's
  own disposition records the emit_loops wall as absent at
  that base and gating current master — not a master-tree
  verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check against `49e0376f6`).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n578-*`, at `f5df18eb2`;
the mid-round master move `49e0376f6` touches only the
`GIR_selfhost_worklist.md` umbrella doc, no compiled path):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs: OK 3`
against CPython (peak 0.9 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995`, `:2132`, `:2271`, `:2421`, `:2579`, `:2735` and
`:2890`, verified live this round) to name the bug and the
closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n582: walls ancestry-checked on master `9c424ef19` and stand at pre-decision re-check `bd285f70b` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n582-gir-selfhost-worklist-part4`, branch
`work/a20n582-gir-selfhost-worklist-part4`, HEAD `9c424ef19`
(== master at round start; master moved during the round to
`bd285f70b`, the a20n581/a20n583 lands — the `HEAD..master`
diff names only
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`
and `GIR_selfhost_worklist.md`, no compiled path — and the
walls were re-checked against that tree immediately before
the build decision; they stand there too). Verdict:
**partial** (ancestry + fresh reference evidence; binary
clause not taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check
  against `bd285f70b`), and the same range on successor lane
  a20n542's branch is empty (count 0) — so its `-> int`
  emit_loops annotation fix, in-tree/build2-testing at last
  measure, has produced NO new commit touching
  `emit_loops.py` on that tip.
  `work/a20n542-gir-selfhost-compiled-output-d` still resolves
  to `0eb929bdb54bd28a5b6491150914d00965434135` exactly (the
  doc-delete close fixed by `d61a6751a`; both landed and
  ancestors of master), with 0 commits beyond `0eb929bdb`,
  0 unique commits vs master (`master..a20n542` empty), the
  `ca1272479..a20n542` commits exactly `d61a6751a` code-only
  plus `0eb929bdb` doc-only, and no emit_loops commit or
  follow-on verdict at its tip (read-only git only; sibling
  tree and processes untouched, never touched, waited on,
  or killed). The wall STANDS unaddressed on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86/296 in the `ca1272479` land subject (86/314 in
  `b691a7ea9`'s message/doc text; 296-program pydiff corpus),
  with remainders BinOp-left-drop rc0 diffs, tsolve q4
  SIGSEGV and subscriptable/unpack families, now owned by
  successor lane a20n542. No successor verdict commit exists:
  `git log ca1272479..master` on the compiled-output doc is
  empty (count 0) even against `bd285f70b`, the same range
  from `0eb929bdb..master` is empty (count 0), and a20n542
  has 0 commits beyond `0eb929bdb`. Strings/17, 19, 20 read
  `identical` on fixed5 at base `6181c3fbf`, but that doc's
  own disposition records the emit_loops wall as absent at
  that base and gating current master — not a master-tree
  verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check against `bd285f70b`).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n582-*`, at `9c424ef19`;
the mid-round master move `bd285f70b` touches only the two
docs named above, no compiled path): `tools/pydiff.py`
over strings/17, 19, 20 `3 programs: OK 3` against CPython
(peak 0.8 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.1 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.5 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995`, `:2132`, `:2271`, `:2421`, `:2579`, `:2735` and
`:2890`, verified live on this tree, plus `:3053` verified
live on master `bd285f70b`) to name the bug and the
closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n590: walls ancestry-checked on master `b115ee889` and stand at pre-decision re-check — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n590-gir-selfhost-worklist-part4`, branch
`work/a20n590-gir-selfhost-worklist-part4`, HEAD `fff61b964`
(== the a20n588 part2 land; master is 4 ahead at
`b115ee889` — the `HEAD..master` diff names only
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`,
a gate-ledger doc and `tools/suite.py`, no compiled-path
source — and the walls were
re-checked against that tree immediately before the build
decision; they stand there too). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0, re-measured at the pre-decision re-check
  against `b115ee889`), and the same range on successor lane
  a20n542's branch is empty (count 0) — so its `-> int`
  emit_loops annotation fix, in-tree/build2-testing at last
  measure, has produced NO new commit touching
  `emit_loops.py` on that tip.
  `work/a20n542-gir-selfhost-compiled-output-d` still resolves
  to `0eb929bdb54bd28a5b6491150914d00965434135` exactly (the
  doc-delete close fixed by `d61a6751a`; both landed and
  ancestors of master), with 0 commits beyond `0eb929bdb`,
  0 unique commits vs master (`master..a20n542` empty), the
  `ca1272479..a20n542` commits exactly `d61a6751a` code-only
  plus `0eb929bdb` doc-only, and no emit_loops commit or
  follow-on verdict at its tip (read-only git only; sibling
  tree and processes untouched, never touched, waited on,
  or killed). The wall STANDS unaddressed on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86/296 in the `ca1272479` land subject (86/314 in
  `b691a7ea9`'s message/doc text; 296-program pydiff corpus),
  with remainders BinOp-left-drop rc0 diffs, tsolve q4
  SIGSEGV and subscriptable/unpack families, now owned by
  successor lane a20n542. No successor verdict commit exists:
  `git log ca1272479..master` on the compiled-output doc is
  empty (count 0) even against `b115ee889`, the same range
  from `0eb929bdb..master` is empty (count 0), and a20n542
  has 0 commits beyond `0eb929bdb`. Strings/17, 19, 20 read
  `identical` on fixed5 at base `6181c3fbf`, but that doc's
  own disposition records the emit_loops wall as absent at
  that base and gating current master — not a master-tree
  verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check against `b115ee889`).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n590-*`, at `fff61b964`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs: OK 3`
against CPython (peak 0.8 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995`, `:2132`, `:2271`, `:2421`, `:2579`, `:2735`,
`:2890`, `:3053` and `:3218`, verified live on this tree,
plus `:3381` verified live on master `b115ee889`) to name
the bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 on this tree and on master `b115ee889` this round). This
doc must not be deleted on reference-path results alone.

## Status (2026-12-15, a20n595: walls ancestry-checked on master `71ebba2be` and stand at pre-decision re-check `807e6906e` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n595-gir-selfhost-worklist-part4`, branch
`work/a20n595-gir-selfhost-worklist-part4`, HEAD `71ebba2be`
(== master at round start, the a20n594 land; master moved
during the round to `807e6906e`, the a20n592 land — the
`HEAD..master` diff names only
`bugs/focus/GIR_selfhost_worklist.md`, no compiled path — and
the walls were re-checked against that tree immediately
before the build decision; they stand there too). Verdict:
**partial** (ancestry + fresh reference evidence; binary
clause not taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0 of 317 commits at `71ebba2be`, 320 at the
  pre-decision re-check against `807e6906e`), and the same
  range on successor lane a20n542's branch is empty
  (count 0) — so its `-> int` emit_loops annotation fix,
  in-tree/build2-testing at last measure, has produced NO
  new commit touching `emit_loops.py` on that tip.
  `work/a20n542-gir-selfhost-compiled-output-d` still resolves
  to `0eb929bdb54bd28a5b6491150914d00965434135` exactly (the
  doc-delete close fixed by `d61a6751a`; both landed and
  ancestors of master), with 0 commits beyond `0eb929bdb`,
  0 unique commits vs master (`master..a20n542` empty), the
  `ca1272479..a20n542` commits exactly `d61a6751a` code-only
  plus `0eb929bdb` doc-only, and no emit_loops commit or
  follow-on verdict at its tip (read-only git only; sibling
  tree and processes untouched, never touched, waited on,
  or killed). The wall STANDS unaddressed on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86/296 in the `ca1272479` land subject (86/314 in
  `b691a7ea9`'s message/doc text; 296-program pydiff corpus),
  with remainders BinOp-left-drop rc0 diffs, tsolve q4
  SIGSEGV and subscriptable/unpack families, now owned by
  successor lane a20n542. No successor verdict commit exists:
  `git log ca1272479..master` on the compiled-output doc is
  empty (count 0) even against `807e6906e`, the same range
  from `0eb929bdb..master` is empty (count 0), and a20n542
  has 0 commits beyond `0eb929bdb`. Strings/17, 19, 20 read
  `identical` on fixed5 at base `6181c3fbf`, but that doc's
  own disposition records the emit_loops wall as absent at
  that base and gating current master — not a master-tree
  verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check against `807e6906e`).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n595-*`, at `71ebba2be`;
the mid-round master move `807e6906e` touches only the
`GIR_selfhost_worklist.md` umbrella doc, no compiled path):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs: OK 3`
against CPython (peak 0.9 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.1 GB);
`test_rowless_list_repr.py` PASS (peak 0.3 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995`, `:2132`, `:2271`, `:2421`, `:2579`, `:2735`,
`:2890`, `:3053`, `:3218`, `:3381` and `:3544`, verified
live on this tree and on master `807e6906e`) to name the
bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n599: walls ancestry-checked on master `7204a34dd` and stand at pre-decision re-check `77529b6e9` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n599-gir-selfhost-worklist-part4`, branch
`work/a20n599-gir-selfhost-worklist-part4`, HEAD `7204a34dd`
(== master at round start; master moved during the round to
`77529b6e9`, the a20n598 land — the `HEAD..master` diff names
only `CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`,
no compiled path — and the walls were re-checked against
that tree immediately before the build decision; they stand
there too).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0 of 327 commits at `7204a34dd`, 329 at the
  pre-decision re-check against `77529b6e9`), and the same
  range on successor lane a20n542's branch is empty
  (count 0) — so its `-> int` emit_loops annotation fix,
  in-tree/build2-testing at last measure, has produced NO
  new commit touching `emit_loops.py` on that tip.
  `work/a20n542-gir-selfhost-compiled-output-d` still resolves
  to `0eb929bdb54bd28a5b6491150914d00965434135` exactly (the
  doc-delete close fixed by `d61a6751a`; both landed and
  ancestors of master), with 0 commits beyond `0eb929bdb`,
  0 unique commits vs master (`master..a20n542` empty), the
  `ca1272479..a20n542` commits exactly `d61a6751a` code-only
  plus `0eb929bdb` doc-only, and no emit_loops commit or
  follow-on verdict at its tip (read-only git only; sibling
  tree and processes untouched, never touched, waited on,
  or killed). The wall STANDS unaddressed on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86/296 in the `ca1272479` land subject (86/314 in
  `b691a7ea9`'s message/doc text; 296-program pydiff corpus),
  with remainders BinOp-left-drop rc0 diffs, tsolve q4
  SIGSEGV and subscriptable/unpack families, now owned by
  successor lane a20n542. No successor verdict commit exists:
  `git log ca1272479..master` on the compiled-output doc is
  empty (count 0), the same range from `0eb929bdb..master`
  is empty (count 0), and a20n542 has 0 commits beyond
  `0eb929bdb`. Strings/17, 19, 20 read `identical` on fixed5
  at base `6181c3fbf`, but that doc's own disposition records
  the emit_loops wall as absent at that base and gating
  current master — not a master-tree verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n599-*`, at `7204a34dd`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs: OK 3`
against CPython (peak 0.8 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995`, `:2132`, `:2271`, `:2421`, `:2579`, `:2735`,
`:2890`, `:3053`, `:3218`, `:3381` and `:3544`, verified
live on this tree, plus `:3711` verified live on master
`77529b6e9`) to name the
bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n605: walls ancestry-checked on master `1537376e6` and stand at pre-decision re-check `a53299d36` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n605-gir-selfhost-worklist-part4`, branch
`work/a20n605-gir-selfhost-worklist-part4`, HEAD `733ef959f`
(== master at round start, the a20n604 land; master moved
during the round to `1537376e6`, the a20n601 land, and then
to `a53299d36`, the a20n606 land — the `HEAD..master` diff
names only `GIR_selfhost_worklist-part2.md` and
`GIR_selfhost_worklist-part7-part1-part1.md`, no compiled
path — and the walls were re-checked against that tree
immediately before the build decision; they stand there
too). Verdict: **partial** (ancestry + fresh reference
evidence; binary clause not taken because the briefed
walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0 of 338 commits at `733ef959f`, 341 at
  `1537376e6`, 343 at the pre-decision re-check against
  `a53299d36`), and the same range on successor lane
  a20n542's branch is empty (count 0) — so its `-> int`
  emit_loops annotation fix, in-tree/build2-testing at last
  measure, has produced NO new commit touching
  `emit_loops.py` on that tip.
  `work/a20n542-gir-selfhost-compiled-output-d` still resolves
  to `0eb929bdb54bd28a5b6491150914d00965434135` exactly (the
  doc-delete close fixed by `d61a6751a`; both landed and
  ancestors of master), with 0 commits beyond `0eb929bdb`,
  0 unique commits vs master (`master..a20n542` empty), the
  `ca1272479..a20n542` commits exactly `d61a6751a` code-only
  plus `0eb929bdb` doc-only, and no emit_loops commit or
  follow-on verdict at its tip (read-only git only; sibling
  tree and processes untouched, never touched, waited on,
  or killed). The wall STANDS unaddressed on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86/296 in the `ca1272479` land subject (86/314 in
  `b691a7ea9`'s message/doc text; 296-program pydiff corpus),
  with remainders BinOp-left-drop rc0 diffs, tsolve q4
  SIGSEGV and subscriptable/unpack families, now owned by
  successor lane a20n542. No successor verdict commit exists:
  `git log ca1272479..master` on the compiled-output doc is
  empty (count 0), the same range from `0eb929bdb..master`
  is empty (count 0), and a20n542 has 0 commits beyond
  `0eb929bdb`. Strings/17, 19, 20 read `identical` on fixed5
  at base `6181c3fbf`, but that doc's own disposition records
  the emit_loops wall as absent at that base and gating
  current master — not a master-tree verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n605-*`, at `733ef959f`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs: OK 3`
against CPython (peak 0.9 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995`, `:2132`, `:2271`, `:2421`, `:2579`, `:2735`,
`:2890`, `:3053`, `:3218`, `:3381`, `:3544` and `:3711`,
verified live on this tree and on master `1537376e6`, plus
`:3877` on this tree) to name the
bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n610: walls ancestry-checked on master `52e989302` and stand at pre-decision re-check `9a5a169ce` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n610-gir-selfhost-worklist-part4`, branch
`work/a20n610-gir-selfhost-worklist-part4`, HEAD `52e989302`
(== master at round start, the a20n608 land; master moved
during the round to `9a5a169ce`, the a20n609 land — the
`HEAD..master` diff names only
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`,
no compiled path — and the walls were re-checked against
that tree immediately before the build decision; they stand
there too). Verdict: **partial** (ancestry + fresh reference
evidence; binary clause not taken because the briefed
walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0 of 351 commits at `52e989302`, 353 at the
  pre-decision re-check against `9a5a169ce`), and the same
  range on successor lane a20n542's branch is empty
  (count 0) — so its `-> int` emit_loops annotation fix,
  in-tree/build2-testing at last measure, has produced NO
  new commit touching `emit_loops.py` on that tip.
  `work/a20n542-gir-selfhost-compiled-output-d` still resolves
  to `0eb929bdb54bd28a5b6491150914d00965434135` exactly (the
  doc-delete close fixed by `d61a6751a`; both landed and
  ancestors of master), with 0 commits beyond `0eb929bdb`,
  0 unique commits vs master (`master..a20n542` empty), the
  `ca1272479..a20n542` commits exactly `d61a6751a` code-only
  plus `0eb929bdb` doc-only, and no emit_loops commit or
  follow-on verdict at its tip (read-only git only; sibling
  tree and processes untouched, never touched, waited on,
  or killed). The wall STANDS unaddressed on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86/296 in the `ca1272479` land subject (86/314 in
  `b691a7ea9`'s message/doc text; 296-program pydiff corpus),
  with remainders BinOp-left-drop rc0 diffs, tsolve q4
  SIGSEGV and subscriptable/unpack families, now owned by
  successor lane a20n542. No successor verdict commit exists:
  `git log ca1272479..master` on the compiled-output doc is
  empty (count 0), the same range from `0eb929bdb..master`
  is empty (count 0), and a20n542 has 0 commits beyond
  `0eb929bdb`. Strings/17, 19, 20 read `identical` on fixed5
  at base `6181c3fbf`, but that doc's own disposition records
  the emit_loops wall as absent at that base and gating
  current master — not a master-tree verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n610-*`, at `52e989302`;
the mid-round master move `9a5a169ce` touches only the
CODEGEN stage2 doc, no compiled path):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs: OK 3`
against CPython (peak 0.9 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995`, `:2132`, `:2271`, `:2421`, `:2579`, `:2735`,
`:2890`, `:3053`, `:3218`, `:3381`, `:3544`, `:3711` and
`:3877`, verified live on this tree, plus `:4048` verified
live on master `9a5a169ce`) to name the bug and the closing
commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n615: walls ancestry-checked on master `b2ab9bd4b` and stand at pre-decision re-check — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n615-gir-selfhost-worklist-part4`, branch
`work/a20n615-gir-selfhost-worklist-part4`, HEAD `b2ab9bd4b`
(== master at round start and at the pre-decision re-check;
`b2ab9bd4b` is the a20n611 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed walls stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall
  (a20n499 measured at `b44d5772e`, 13 sites): `git log
  b44d5772e..master -- mojo/backend_gimple/emit_loops.py` is
  EMPTY (count 0 of 363 commits at `b2ab9bd4b`, re-measured
  at the pre-decision re-check), and the same range on
  successor lane a20n542's branch is empty (count 0) — so
  its `-> int` emit_loops annotation fix, in-tree/build2-testing
  at last measure, has produced NO new commit touching
  `emit_loops.py` on that tip.
  `work/a20n542-gir-selfhost-compiled-output-d` still resolves
  to `0eb929bdb54bd28a5b6491150914d00965434135` exactly (the
  doc-delete close fixed by `d61a6751a`; both landed and
  ancestors of master), with 0 commits beyond `0eb929bdb`,
  0 unique commits vs master (`master..a20n542` empty), the
  `ca1272479..a20n542` commits exactly `d61a6751a` code-only
  plus `0eb929bdb` doc-only, and no emit_loops commit or
  follow-on verdict at its tip (read-only git only; sibling
  tree and processes untouched, never touched, waited on,
  or killed). The wall STANDS unaddressed on master.
- int-len fixed5 binary verdict: loci 1-5 are all ancestors
  of master (`1bc63a1c6` `_fwg_children`, `38352a9bb`,
  `576045936`, `85bff83a3`, `f33b2f55b`; also `126e6bd29`
  `_is_instance` and `ac0b60267` ctor), and the fixed5 verdict
  is RECORDED — `b691a7ea9` landed as `ca1272479`
  (ancestor YES), Status at
  `the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md).md:1750` — but it is
  RED, not cleared for this doc: corpus 10/18 identical,
  recount 86/296 in the `ca1272479` land subject (86/314 in
  `b691a7ea9`'s message/doc text; 296-program pydiff corpus),
  with remainders BinOp-left-drop rc0 diffs, tsolve q4
  SIGSEGV and subscriptable/unpack families, now owned by
  successor lane a20n542. No successor verdict commit exists:
  `git log ca1272479..master` on the compiled-output doc is
  empty (count 0), the same range from `0eb929bdb..master`
  is empty (count 0), and a20n542 has 0 commits beyond
  `0eb929bdb`. Strings/17, 19, 20 read `identical` on fixed5
  at base `6181c3fbf`, but that doc's own disposition records
  the emit_loops wall as absent at that base and gating
  current master — not a master-tree verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: the walls stand
by ancestry measured immediately before the build decision.
No `--no-cache` used anywhere this round. The last recorded
master-tree probe verdict remains a20n487's second entry
above (build GREEN on `f1e74b1f8` but probes DIFFERENT
crashes, 1796/2369/2345 diff lines); no `identical` claim
is made here for a master tree, and ancestry alone is not
a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n615-*`, at `b2ab9bd4b`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs: OK 3`
against CPython (peak 0.9 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once BOTH walls clear (re-check
ancestry against the then-master first; a20n542 owns both
remainders): (1) an emit_loops x13 fix landed on master
AND the int-len fixed-rebuild corpus-probe verdict
(fixed5 successor) recorded on a master tree; (2) one sole
gb30 fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995`, `:2132`, `:2271`, `:2421`, `:2579`, `:2735`,
`:2890`, `:3053`, `:3218`, `:3381`, `:3544`, `:3711`,
`:3877` and `:4048`, verified live on this tree ==
master `b2ab9bd4b`) to name the bug and the closing
commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n623: emit_loops x13 CLEARED on master (`dc2381982` via `abf8ed030`); binary BinOp/q4 walls stand at pre-decision re-check against master `ff9cc4057` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n623-gir-selfhost-worklist-part4`, branch
`work/a20n623-gir-selfhost-worklist-part4`, HEAD `7438bc0b3`
(the a20n619 land; == master at round start). Master moved
during the round to `ff9cc4057` (the a20n620 land; the
`HEAD..master` diff names only
`GIR_selfhost_worklist-part7-part1-part1.md`, no compiled
path), and the walls were re-checked against that tree
immediately before the build decision; they stand there too.
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because the briefed binary walls
stand).

Walls, ancestry-checked on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; re-check before any
future build):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall:
  CLEARED. Fix `dc2381982` ("pin `_gen_for_list` return ->
  int") IS an ancestor of HEAD and of master (landed via
  parent interim `abf8ed030`); it is the sole commit in
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  (count 1, vs count 0 in every prior round). a20n619's
  sole gb30 build from a master tree linked rc0 (peak
  19.0 GB) with the trivial `print(1)` ladder rc0 — the
  gcc/link half is closed; do not duplicate the fix here.
- Binary probe wall STANDS (a20n542 scope): a20n619's
  probes on that master-tree binary are still RED —
  corpus 10/18 identical (`PROBE_RC=1`), verbatim
  `m1/m2/m4/m5/q1/t5/tc` rc0 DIFFERENT (the BinOp
  LEFT-operand-drop class, same diff-line counts as
  fixed5) plus `q4 rc=139` tsolve SIGSEGV. No successor
  verdict commit exists: `work/a20n542-gir-selfhost-compiled-output-d`
  resolves to `dc2381982b5ebe3d5723e47668a71eb24facee3c`
  exactly (1 commit beyond `0eb929bdb`, 0 commits beyond
  `dc2381982`, 0 unique commits vs master — `master..a20n542`
  empty), and `git log ca1272479..master` on the
  compiled-output doc is empty (count 0). The BinOp
  presence fix itself (`mojo/middle/comptime.py` `_eci`
  `IdentExpr` arm, ~2237: `node.name in bindings` presence
  test instead of `.get()` miss + `isinstance`) is present
  ONLY as an uncommitted change in the a20n542 worktree
  (read-only `git status`/`diff` there: M
  `mojo/middle/comptime.py`, M `mojo/middle/coro.py`) — it
  is on neither that branch's tip nor master (`git log
  dc2381982..master -- mojo/middle/comptime.py
  mojo/middle/coro.py mojo/backend_gimple/emit_loops.py`
  is empty; `git diff dc2381982 HEAD` on those two files
  is empty). An uncommitted sibling-tree change plus a
  build3 measure is not a master-tree verdict. Not cleared.
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: the binary walls
stand by ancestry + a20n619's master-tree probe measure,
re-checked immediately before the build decision. No
`--no-cache` used anywhere this round (no cas.py bug is
proven or claimed). The last recorded master-tree probe
verdict is a20n619's above (build GREEN rc0, corpus 10/18
RED verbatim); no `identical` claim is made here for
strings/17, 19, 20 on a master-tree binary, and ancestry
alone is not a binary verdict for this base.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n623-*`, at `7438bc0b3`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs: OK 3`
against CPython (peak 0.8 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet before
this edit: `python3 tools/dangling_doc_refs.py --ratchet`
rc=0 (539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once the binary wall clears
(re-check ancestry against the then-master first; a20n542
owns the BinOp/q4 remainders): (1) a20n542 lands its
BinOp presence fix (and any q4 fix) on master AND records
the corpus successor verdict on a master tree — the
emit_loops half of step (1) in prior rounds is done
(`dc2381982`); (2) one sole gb30 fleet-form build from
that tree, absolute out dir, no nested memcap / sibling /
CAS binary, no `--no-cache`: `python3 tools/memslot.py
--gb 30 --minutes 240 -- python3 tools/selfhost_probe.py
build <abs-out>`; (3) trivial `print(1)` probe `identical`
first, then probes strings/17, 19, 20 all `identical`
(required, not merely build-green) with
`mojo_repr_list_kinds (` counts 1/2/4, plus
`SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line, rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`, `:1854`,
`:1995`, `:2132`, `:2271`, `:2421`, `:2579`, `:2735`,
`:2890`, `:3053`, `:3218`, `:3381`, `:3544`, `:3711`,
`:3877`, `:4048`, `:4235` and `:4387`, verified live on
this tree) to name the bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to zero-NEW.
Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n629: emit_loops x13 CLEARED on master (`dc2381982` via `abf8ed030`); remaining binary walls stand at re-check against master `553775589` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n629-gir-selfhost-worklist-part4`, branch
`work/a20n629-gir-selfhost-worklist-part4`, HEAD `553775589`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because the briefed binary walls
stand in successor lane a20n542's scope).

Walls, ancestry-checked FIRST on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; read-only git only
on the sibling branch, sibling tree/processes never
touched, waited on, killed, or built from):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall:
  CLEARED, as briefed. Fix `dc2381982` ("pin `_gen_for_list`
  return -> int") IS an ancestor of HEAD and of master
  (landed via parent interim `abf8ed030`); it is the sole
  commit in `b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` (count 1). a20n619's
  and a20n620's sole gb30 builds from master trees linked
  rc0 (peak 19.0 GB in a20n619) — the gcc/link half is
  closed; do not duplicate the fix here.
- n542 follow-ons: NONE beyond `dc2381982`.
  `work/a20n542-gir-selfhost-compiled-output-d` resolves to
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` exactly, with
  0 commits beyond `dc2381982` and 0 unique commits vs
  master (`master..a20n542` empty); `git log
  ca1272479..master` on the compiled-output doc
  (the fresh-operand free census (commit history, 2026-12-08))
  is empty (count 0), and `git diff dc2381982..master` on
  `mojo/middle/comptime.py`, `mojo/middle/coro.py` and
  `mojo/backend_gimple/emit_loops.py` is 0 lines.
- BinOp-left-drop wall STANDS: the `_eci` presence fix
  (`mojo/middle/comptime.py:2237`) is NOT on the tip or on
  master — HEAD there still reads
  `v = bindings.get(node.name)` this round (no
  `node.name in bindings` presence test). At last measure
  the fix was uncommitted-only in the sibling tree; no
  commit has landed it since. a20n619's master-tree probes
  remain the recorded verdict: corpus 10/18 identical,
  `m1/m2/m4/m5/q1/t5/tc` rc0 DIFFERENT (BinOp LEFT-operand-
  drop class) plus `q4 rc=139` tsolve SIGSEGV.
  Subscriptable/unpack remainders stand in the same scope.
- refuse-multi-slot coro wall STANDS: `DBG53` has 0 hits
  on HEAD and on the n542 tip this round (`git grep -n
  DBG53 <rev> -- '*.py'` wc -l 0/0), so the DBG53 fix
  remains uncommitted-only in the sibling tree. a20n620's
  recorded master-tree probes stand: funcs/26 plus the
  generator shapes rc1 (coro refuse-multi-slot misfire),
  and the print-separator/`_slit` rc0 family (funcs/41/43
  DIFFERENT).
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: this is the
explicit skip justification — the walls were re-checked
immediately before the build decision (`553775589` ==
master, diff on the loci above 0 lines vs `dc2381982`), so
a sole gb30 build from this tree would only re-measure
a20n620's RED (rc0-linked probes DIFFERENT/rc1 on
funcs/26, 41, 43 and corpus 10/18) and could not produce
the required `identical` verdicts for strings/17, 19, 20.
No `--no-cache` used anywhere this round (no cas.py bug
is proven). No `identical` claim is made here for
strings/17, 19, 20 on a master-tree binary at this base,
and ancestry alone is not a binary verdict.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n629-*`, at `553775589`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs:
OK 3` against CPython (peak 0.9 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet
before this edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files,
90 bare across 46 files, all at or below baseline);
re-run after. No production code touched; no
stdlib/test_gimple delta owed.

Exact closing sequence once the remaining binary walls
clear (re-check ancestry against the then-master FIRST,
before queueing any build; successor lane a20n542 owns
the compiled-output remainders): (1) a20n542 lands its
BinOp `_eci` presence fix, the DBG53/coro
refuse-multi-slot fix, the print-separator/`_slit` fix,
the q4 tsolve fix and the subscriptable/unpack remainders
on master AND records the corpus successor verdict on a
master tree — the emit_loops half of step (1) in prior
rounds is done (`dc2381982`); (2) one sole gb30
fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line (both verified
live this round, part4 present), rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:4048`,
`:4102`, `:4235`, `:4387` and `:4539`, verified live this
round) to name the bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW. Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n633: emit_loops x13 CLEARED on master (`dc2381982` via `abf8ed030`); remaining binary walls stand at re-check against master `9f4fd38fb` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n633-gir-selfhost-worklist-part4`, branch
`work/a20n633-gir-selfhost-worklist-part4`, HEAD `9f4fd38fb`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because the briefed binary walls
stand in successor lane a20n542's scope).

Walls, ancestry-checked FIRST on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; read-only git only
on the sibling branch, sibling tree/processes never
touched, waited on, killed, or built from):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall:
  CLEARED, as briefed. Fix `dc2381982` ("pin `_gen_for_list`
  return -> int") IS an ancestor of HEAD and of master
  (landed via parent interim `abf8ed030`); it is the sole
  commit in `b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` (count 1). a20n619's
  and a20n620's sole gb30 builds from master trees linked
  rc0 — the gcc/link half is closed; do not duplicate the
  fix here.
- n542 follow-ons: NONE beyond `dc2381982`.
  `work/a20n542-gir-selfhost-compiled-output-d` resolves to
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` exactly, with
  0 commits beyond `dc2381982` and 0 unique commits vs
  master (`master..a20n542` empty); `git log
  ca1272479..master` and `git log dc2381982..master` on the
  compiled-output doc
  (the fresh-operand free census (commit history, 2026-12-08))
  are each empty (count 0/0), and `git diff
  dc2381982..master` on `mojo/middle/comptime.py`,
  `mojo/middle/coro.py` and
  `mojo/backend_gimple/emit_loops.py` is 0 lines.
- BinOp-left-drop wall STANDS: the `_eci` presence fix
  (`mojo/middle/comptime.py:2237`) is NOT on the tip or on
  master — HEAD and master there still read
  `v = bindings.get(node.name)` this round. At last measure
  the fix was uncommitted-only in the sibling tree; no
  commit has landed it since (0 commits beyond above).
  a20n619's master-tree probes remain the recorded verdict:
  corpus 10/18 identical, `m1/m2/m4/m5/q1/t5/tc` rc0
  DIFFERENT (BinOp LEFT-operand-drop class) plus `q4
  rc=139` tsolve SIGSEGV. Subscriptable/unpack remainders
  stand in the same scope.
- refuse-multi-slot coro wall STANDS: `DBG53` has 0 hits
  on HEAD, on the n542 tip and on master this round
  (`git grep -n DBG53 <rev> -- '*.py'` wc -l 0/0/0), so the
  DBG53 fix remains uncommitted-only in the sibling tree.
  a20n620's recorded master-tree probes stand: funcs/26
  plus the generator shapes rc1 (coro refuse-multi-slot
  misfire), and the print-separator/`_slit` rc0 family
  (funcs/41/43 DIFFERENT).
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: this is the
explicit skip justification — the walls were re-checked
immediately before the build decision (`9f4fd38fb` ==
master, diff on the loci above 0 lines vs `dc2381982`, n542
tip exactly `dc2381982`), so a sole gb30 build from this
tree would only re-measure a20n620's RED (rc0-linked probes
DIFFERENT/rc1 on funcs/26, 41, 43 and corpus 10/18 RED in
a20n619) and could not produce the required `identical`
verdicts for strings/17, 19, 20. No `--no-cache` used
anywhere this round (no cas.py bug is proven). No
`identical` claim is made here for strings/17, 19, 20 on a
master-tree binary at this base, and ancestry alone is not
a binary verdict.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n633-*`, at `9f4fd38fb`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs:
OK 3` against CPython (peak 0.8 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet
before this edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files,
90 bare across 46 files, all at or below baseline);
re-run after. No production code touched; no
stdlib/test_gimple delta owed.

Exact closing sequence once the remaining binary walls
clear (re-check ancestry against the then-master FIRST,
before queueing any build; successor lane a20n542 owns
the compiled-output remainders): (1) a20n542 lands its
BinOp `_eci` presence fix, the DBG53/coro
refuse-multi-slot fix, the print-separator/`_slit` fix,
the q4 tsolve fix and the subscriptable/unpack remainders
on master AND records the corpus successor verdict on a
master tree — the emit_loops half of step (1) in prior
rounds is done (`dc2381982`); (2) one sole gb30
fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line (both verified
live this round, part4 present), rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`,
`:1854`, `:1995`, `:2132`, `:2271`, `:2421`, `:2579`,
`:2735`, `:2890`, `:3053`, `:3218`, `:3381`, `:3544`,
`:3711`, `:3877`, `:4048`, `:4102`, `:4235`, `:4387` and
`:4539`, verified live this round, 26 hits) to name the
bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW. Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n638: emit_loops x13 CLEARED on master (`dc2381982` via `abf8ed030`); remaining binary walls stand — a20n542 tip exactly `dc2381982`, 0 beyond/0 unique — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n638-gir-selfhost-worklist-part4`, branch
`work/a20n638-gir-selfhost-worklist-part4`, HEAD `c8858f5fe`
(== master at round start and at the pre-decision re-check;
`c8858f5fe` is the a20n637 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed binary walls stand in successor
lane a20n542's scope).

Walls, ancestry-checked FIRST on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; read-only git only
on the sibling branch, sibling tree/processes never
touched, waited on, killed, or built from):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall:
  CLEARED, as briefed. Fix `dc2381982` ("pin `_gen_for_list`
  return -> int") IS an ancestor of HEAD and of master
  (landed via parent interim `abf8ed030`); it is the sole
  commit in `b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` (count 1). a20n619's
  and a20n620's sole gb30 builds from master trees linked
  rc0 — the gcc/link half is closed; do not duplicate the
  fix here.
- n542 follow-ons: NONE beyond `dc2381982`.
  `work/a20n542-gir-selfhost-compiled-output-d` resolves to
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` exactly, with
  0 commits beyond `dc2381982` and 0 unique commits vs
  master (`master..a20n542` empty); `git log
  ca1272479..master` and `git log dc2381982..master` on the
  compiled-output doc
  (the fresh-operand free census (commit history, 2026-12-08))
  are each empty (count 0/0), and `git diff
  dc2381982..master` on `mojo/middle/comptime.py`,
  `mojo/middle/coro.py` and
  `mojo/backend_gimple/emit_loops.py` is 0 lines.
- BinOp-left-drop wall STANDS: the `_eci` presence fix
  (`mojo/middle/comptime.py:2237`) is NOT on the tip or on
  master — HEAD and master there still read
  `v = bindings.get(node.name)` this round (grep/sed
  verified at both checks). At last measure the fix was
  uncommitted-only in the sibling tree; no commit has
  landed it since (0 commits beyond above). a20n619's
  master-tree probes remain the recorded verdict: corpus
  10/18 identical, `m1/m2/m4/m5/q1/t5/tc` rc0 DIFFERENT
  (BinOp LEFT-operand-drop class) plus `q4 rc=139` tsolve
  SIGSEGV. Subscriptable/unpack remainders stand in the
  same scope.
- refuse-multi-slot coro wall STANDS: `DBG53` has 0 hits
  on HEAD, on the n542 tip and on master this round
  (`git grep -n DBG53 <rev> -- '*.py'` wc -l 0/0/0), so the
  DBG53 fix remains uncommitted-only in the sibling tree.
  a20n620's recorded master-tree probes stand: funcs/26
  plus the generator shapes rc1 (coro refuse-multi-slot
  misfire), and the print-separator/`_slit` rc0 family
  (funcs/41/43 DIFFERENT).
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: this is the
explicit skip justification — the walls were re-checked
immediately before the build decision (`c8858f5fe` ==
master, diff on the loci above 0 lines vs `dc2381982`,
n542 tip exactly `dc2381982`), so a sole gb30 build from
this tree would only re-measure a20n620's RED (rc0-linked
probes DIFFERENT/rc1 on funcs/26, 41, 43 and corpus 10/18
RED in a20n619) and could not produce the required
`identical` verdicts for strings/17, 19, 20. No
`--no-cache` used anywhere this round (no cas.py bug is
proven). No `identical` claim is made here for
strings/17, 19, 20 on a master-tree binary at this base,
and ancestry alone is not a binary verdict.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n638-*`, at `c8858f5fe`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs:
OK 3` against CPython (peak 0.9 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet
before this edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files,
90 bare across 46 files, all at or below baseline);
re-run after. No production code touched; no
stdlib/test_gimple delta owed.

Exact closing sequence once the remaining binary walls
clear (re-check ancestry against the then-master FIRST,
before queueing any build; successor lane a20n542 owns
the compiled-output remainders): (1) a20n542 lands its
BinOp `_eci` presence fix, the DBG53/coro
refuse-multi-slot fix, the print-separator/`_slit` fix,
the q4 tsolve fix and the subscriptable/unpack remainders
on master AND records the corpus successor verdict on a
master tree — the emit_loops half of step (1) in prior
rounds is done (`dc2381982`); (2) one sole gb30
fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line (both verified
live this round, part4 present), rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`,
`:1854`, `:1995`, `:2132`, `:2271`, `:2421`, `:2579`,
`:2735`, `:2890`, `:3053`, `:3218`, `:3381`, `:3544`,
`:3711`, `:3877`, `:4048`, `:4102`, `:4235`, `:4387`,
`:4539`, `:4699` and `:4857`, verified live this round,
28 hits) to name the bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW. Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n642: emit_loops x13 CLEARED on master (`dc2381982` via `abf8ed030`); remaining binary walls stand — a20n542 tip exactly `dc2381982`, 0 beyond/0 unique — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n642-gir-selfhost-worklist-part4`, branch
`work/a20n642-gir-selfhost-worklist-part4`, HEAD `3e223df04`
(== master at round start and at the pre-decision re-check;
`3e223df04` is the a20n639 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed binary walls stand in successor
lane a20n542's scope).

Walls, ancestry-checked FIRST on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; read-only git only
on the sibling branch, sibling tree/processes never
touched, waited on, killed, or built from):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall:
  CLEARED, as briefed. Fix `dc2381982` ("pin `_gen_for_list`
  return -> int") IS an ancestor of HEAD and of master
  (landed via parent interim `abf8ed030`); it is the sole
  commit in `b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` (count 1). a20n619's
  and a20n620's sole gb30 builds from master trees linked
  rc0 — the gcc/link half is closed; do not duplicate the
  fix here.
- n542 follow-ons: NONE beyond `dc2381982`.
  `work/a20n542-gir-selfhost-compiled-output-d` resolves to
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` exactly, with
  0 commits beyond `dc2381982` and 0 unique commits vs
  master (`master..a20n542` empty); `git log
  ca1272479..master` and `git log dc2381982..master` on the
  compiled-output doc
  (the fresh-operand free census (commit history, 2026-12-08))
  are each empty (count 0/0), and `git diff
  dc2381982..master` on `mojo/middle/comptime.py`,
  `mojo/middle/coro.py` and
  `mojo/backend_gimple/emit_loops.py` is 0 lines.
- BinOp-left-drop wall STANDS: the `_eci` presence fix
  (`mojo/middle/comptime.py:2237`) is NOT on the tip or on
  master — HEAD, master and the n542 tip there still read
  `v = bindings.get(node.name)` this round (verified at
  both checks). At last measure the fix was
  uncommitted-only in the sibling tree; no commit has
  landed it since (0 commits beyond above). a20n619's
  master-tree probes remain the recorded verdict: corpus
  10/18 identical, `m1/m2/m4/m5/q1/t5/tc` rc0 DIFFERENT
  (BinOp LEFT-operand-drop class) plus `q4 rc=139` tsolve
  SIGSEGV. Subscriptable/unpack remainders stand in the
  same scope.
- refuse-multi-slot coro wall STANDS: `DBG53` has 0 hits
  on HEAD, on the n542 tip and on master this round
  (`git grep -n DBG53 <rev> -- '*.py'` wc -l 0/0/0), so the
  DBG53 fix remains uncommitted-only in the sibling tree.
  a20n620's recorded master-tree probes stand: funcs/26
  plus the generator shapes rc1 (coro refuse-multi-slot
  misfire), and the print-separator/`_slit` rc0 family
  (funcs/41/43 DIFFERENT).
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: this is the
explicit skip justification — the walls were re-checked
immediately before the build decision (`3e223df04` ==
master, diff on the loci above 0 lines vs `dc2381982`,
n542 tip exactly `dc2381982`), so a sole gb30 build from
this tree would only re-measure a20n620's RED (rc0-linked
probes DIFFERENT/rc1 on funcs/26, 41, 43 and corpus 10/18
RED in a20n619) and could not produce the required
`identical` verdicts for strings/17, 19, 20. No
`--no-cache` used anywhere this round (no cas.py bug is
proven). No `identical` claim is made here for
strings/17, 19, 20 on a master-tree binary at this base,
and ancestry alone is not a binary verdict.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n642-*`, at `3e223df04`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs:
OK 3` against CPython (peak 0.8 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet
before this edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files,
90 bare across 46 files, all at or below baseline);
re-run after. No production code touched; no
stdlib/test_gimple delta owed.

Exact closing sequence once the remaining binary walls
clear (re-check ancestry against the then-master FIRST,
before queueing any build; successor lane a20n542 owns
the compiled-output remainders): (1) a20n542 lands its
BinOp `_eci` presence fix, the DBG53/coro
refuse-multi-slot fix, the print-separator/`_slit` fix,
the q4 tsolve fix and the subscriptable/unpack remainders
on master AND records the corpus successor verdict on a
master tree — the emit_loops half of step (1) in prior
rounds is done (`dc2381982`); (2) one sole gb30
fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line (both verified
live this round, part4 present), rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`,
`:1854`, `:1995`, `:2132`, `:2271`, `:2421`, `:2579`,
`:2735`, `:2890`, `:3053`, `:3218`, `:3381`, `:3544`,
`:3711`, `:3877`, `:4048`, `:4102`, `:4235`, `:4387`,
`:4539`, `:4699` and `:4857`, verified live this round,
28 hits) to name the bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW. Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n647: emit_loops x13 CLEARED on master (`dc2381982` via `abf8ed030`); remaining binary walls stand — a20n542 tip exactly `dc2381982`, 0 beyond/0 unique, no NEW follow-ons — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n647-gir-selfhost-worklist-part4`, branch
`work/a20n647-gir-selfhost-worklist-part4`, HEAD `cdf95f7ef`
(== master at round start and at the pre-decision re-check;
`cdf95f7ef` is the a20n645 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed binary walls stand in successor
lane a20n542's scope).

Walls, ancestry-checked FIRST on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; read-only git only
on the sibling branch, sibling tree/processes never
touched, waited on, killed, or built from):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall:
  CLEARED, as briefed. Fix `dc2381982` ("pin `_gen_for_list`
  return -> int") IS an ancestor of HEAD and of master
  (landed via parent interim `abf8ed030`, ancestor verified
  this round); it is the sole commit in
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  (count 1). a20n619's and a20n620's sole gb30 builds from
  master trees linked rc0 — the gcc/link half is closed;
  do not duplicate the fix here.
- n542 follow-ons: NONE beyond `dc2381982`, and NO new
  commits since a20n642. `work/a20n542-gir-selfhost-compiled-output-d`
  resolves to `dc2381982b5ebe3d5723e47668a71eb24facee3c`
  exactly, with 0 commits beyond `dc2381982` and 0 unique
  commits vs master (`master..a20n542` empty); `git log
  ca1272479..master` and `git log dc2381982..master` on the
  compiled-output doc
  (the fresh-operand free census (commit history, 2026-12-08))
  are each empty (count 0/0), and `git diff
  dc2381982..master` on `mojo/middle/comptime.py`,
  `mojo/middle/coro.py` and
  `mojo/backend_gimple/emit_loops.py` is 0 lines.
- BinOp-left-drop wall STANDS: the `_eci` presence fix
  (`mojo/middle/comptime.py:2237`) is NOT on the tip or on
  master — HEAD, master and the n542 tip there still read
  `v = bindings.get(node.name)` this round (verified at
  both checks, `git show <rev>:mojo/middle/comptime.py`
  line 2237). At last measure the fix was
  uncommitted-only in the sibling tree; no commit beyond
  `dc2381982` (above) has landed it since. a20n619's
  master-tree probes remain the recorded verdict: corpus
  10/18 identical, `m1/m2/m4/m5/q1/t5/tc` rc0 DIFFERENT
  (BinOp LEFT-operand-drop class) plus `q4 rc=139` tsolve
  SIGSEGV. Subscriptable/unpack remainders stand in the
  same scope.
- refuse-multi-slot coro wall STANDS: `DBG53` has 0 hits
  on HEAD, on the n542 tip and on master this round
  (`git grep -n DBG53 <rev> -- '*.py'` rc 1, 0/0/0), so the
  DBG53 fix remains uncommitted-only in the sibling tree.
  a20n620's recorded master-tree probes stand: funcs/26
  plus the generator shapes rc1 (coro refuse-multi-slot
  misfire), and the print-separator/`_slit` rc0 family
  (funcs/41/43 DIFFERENT).
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: this is the
explicit skip justification — the walls were re-checked
immediately before the build decision (`cdf95f7ef` ==
master, diff on the loci above 0 lines vs `dc2381982`,
n542 tip exactly `dc2381982` with 0 beyond), so a sole
gb30 build from this tree would only re-measure
a20n620's RED (rc0-linked probes DIFFERENT/rc1 on
funcs/26, 41, 43 and corpus 10/18 RED in a20n619) and
could not produce the required `identical` verdicts for
strings/17, 19, 20. No `--no-cache` used anywhere this
round (no cas.py bug is proven). No `identical` claim is
made here for strings/17, 19, 20 on a master-tree binary
at this base, and ancestry alone is not a binary verdict.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n647-*`, at `cdf95f7ef`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs:
OK 3` against CPython (peak 0.9 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.5 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet
before this edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files,
90 bare across 46 files, all at or below baseline);
re-run after. No production code touched; no
stdlib/test_gimple delta owed.

Exact closing sequence once the remaining binary walls
clear (re-check ancestry against the then-master FIRST,
before queueing any build; successor lane a20n542 owns
the compiled-output remainders): (1) a20n542 lands its
BinOp `_eci` presence fix, the DBG53/coro
refuse-multi-slot fix, the print-separator/`_slit` fix,
the q4 tsolve fix and the subscriptable/unpack remainders
on master AND records the corpus successor verdict on a
master tree — the emit_loops half of step (1) in prior
rounds is done (`dc2381982`); (2) one sole gb30
fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line (both verified
live this round, part4 present), rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`,
`:1854`, `:1995`, `:2132`, `:2271`, `:2421`, `:2579`,
`:2735`, `:2890`, `:3053`, `:3218`, `:3381`, `:3544`,
`:3711`, `:3877`, `:4048`, `:4102`, `:4235`, `:4387`,
`:4539`, `:4699`, `:4857` and `:5026`, verified live this
round, 29 hits) to name the bug and the closing commit,
and run `python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW. Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n655: emit_loops x13 CLEARED on master (`dc2381982` via `abf8ed030`); remaining binary walls stand — a20n542 tip exactly `dc2381982`, 0 beyond/0 unique, no NEW follow-ons — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n655-gir-selfhost-worklist-part4`, branch
`work/a20n655-gir-selfhost-worklist-part4`, HEAD `8d1cf6588`
(== master at round start and at the pre-decision re-check;
`8d1cf6588` is the a20n654 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the briefed binary walls stand in successor
lane a20n542's scope).

Walls, ancestry-checked FIRST on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; read-only git only
on the sibling branch, sibling tree/processes never
touched, waited on, killed, or built from):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall:
  CLEARED, as briefed. Fix `dc2381982` ("pin `_gen_for_list`
  return -> int") IS an ancestor of HEAD and of master
  (landed via parent interim `abf8ed030`, ancestor verified
  this round); it is the sole commit in
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  (count 1 of 493 commits in that range). a20n619's and
  a20n620's sole gb30 builds from master trees linked rc0
  — the gcc/link half is closed; do not duplicate the fix
  here.
- n542 follow-ons: NONE beyond `dc2381982`, and NO new
  commits since a20n647. `work/a20n542-gir-selfhost-compiled-output-d`
  resolves to `dc2381982b5ebe3d5723e47668a71eb24facee3c`
  exactly, with 0 commits beyond `dc2381982` and 0 unique
  commits vs master (`master..a20n542` empty); `git log
  ca1272479..master` and `git log dc2381982..master` on the
  compiled-output doc
  (the fresh-operand free census (commit history, 2026-12-08))
  are each empty (count 0/0), and `git diff
  dc2381982..master` (also `c0b473824..master`) on
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/` and
  `mojo/backend_gimple/emit_loops.py` is 0 lines.
- BinOp-left-drop wall STANDS: the `_eci` presence fix
  (`mojo/middle/comptime.py:2237`) is NOT on the tip or on
  master — HEAD, master and the n542 tip there still read
  `v = bindings.get(node.name)` this round (verified at
  both checks, `git show <rev>:mojo/middle/comptime.py`
  line 2237). At last measure the fix was
  uncommitted-only in the sibling tree; no commit beyond
  `dc2381982` (above) has landed it since. a20n619's
  master-tree probes remain the recorded verdict: corpus
  10/18 identical, `m1/m2/m4/m5/q1/t5/tc` rc0 DIFFERENT
  (BinOp LEFT-operand-drop class) plus `q4 rc=139` tsolve
  SIGSEGV. Subscriptable/unpack remainders stand in the
  same scope.
- refuse-multi-slot coro wall STANDS: `DBG53` has 0 hits
  on HEAD, on the n542 tip and on master this round
  (`git grep -n DBG53 <rev> -- '*.py'` wc -l 0/0/0), so the
  DBG53 fix remains uncommitted-only in the sibling tree.
  a20n620's recorded master-tree probes stand: funcs/26
  plus the generator shapes rc1 (coro refuse-multi-slot
  misfire), and the print-separator/`_slit` rc0 family
  (funcs/41/43 DIFFERENT).
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: this is the
explicit skip justification — the walls were re-checked
immediately before the build decision (`8d1cf6588` ==
master, diff on the loci above 0 lines vs `dc2381982`,
n542 tip exactly `dc2381982` with 0 beyond), so a sole
gb30 build from this tree would only re-measure
a20n620's RED (rc0-linked probes DIFFERENT/rc1 on
funcs/26, 41, 43 and corpus 10/18 RED in a20n619) and
could not produce the required `identical` verdicts for
strings/17, 19, 20. No `--no-cache` used anywhere this
round (no cas.py bug is proven). No `identical` claim is
made here for strings/17, 19, 20 on a master-tree binary
at this base, and ancestry alone is not a binary verdict.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n655-*`, at `8d1cf6588`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs:
OK 3` against CPython (peak 0.9 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet
before this edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files,
90 bare across 46 files, all at or below baseline);
re-run after. No production code touched; no
stdlib/test_gimple delta owed.

Exact closing sequence once the remaining binary walls
clear (re-check ancestry against the then-master FIRST,
before queueing any build; successor lane a20n542 owns
the compiled-output remainders): (1) a20n542 lands its
BinOp `_eci` presence fix, the DBG53/coro
refuse-multi-slot fix, the print-separator/`_slit` fix,
the q4 tsolve fix and the subscriptable/unpack remainders
on master AND records the corpus successor verdict on a
master tree — the emit_loops half of step (1) in prior
rounds is done (`dc2381982`); (2) one sole gb30
fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line (both verified
live this round, part4 present), rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`,
`:1854`, `:1995`, `:2132`, `:2271`, `:2421`, `:2579`,
`:2735`, `:2890`, `:3053`, `:3218`, `:3381`, `:3544`,
`:3711`, `:3877`, `:4048`, `:4102`, `:4235`, `:4387`,
`:4539`, `:4699`, `:4857`, `:5026`, `:5198` and `:5363`,
verified live this round, 31 hits) to name the bug and
the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW. Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n660: emit_loops x13 CLEARED on master (`dc2381982` via `abf8ed030`); remaining binary walls stand — a20n542 tip exactly `dc2381982`, 0 beyond/0 unique, no NEW follow-ons — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n660-gir-selfhost-worklist-part4`, branch
`work/a20n660-gir-selfhost-worklist-part4`, HEAD `03facb367`
(== master at round start and at the pre-decision re-check;
`03facb367` is the a20n659 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the remaining binary walls stand in
successor lane a20n542's scope).

Walls, ancestry-checked FIRST on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; read-only git only
on the sibling branch, sibling tree/processes never
touched, waited on, killed, or built from):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall:
  CLEARED, as briefed. Fix `dc2381982` ("pin `_gen_for_list`
  return -> int") IS an ancestor of HEAD and of master
  (landed via parent interim `abf8ed030`, ancestor verified
  this round); it is the sole commit in
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  (count 1). a20n619's and a20n620's sole gb30 builds from
  master trees linked rc0 — the gcc/link half is closed;
  do not duplicate the fix here.
- n542 follow-ons: NONE beyond `dc2381982`, and NO new
  commits since a20n655. `work/a20n542-gir-selfhost-compiled-output-d`
  resolves to `dc2381982b5ebe3d5723e47668a71eb24facee3c`
  exactly, with 0 commits beyond `dc2381982` and 0 unique
  commits vs master (`master..a20n542` empty); `git log
  ca1272479..master` and `git log dc2381982..master` on the
  compiled-output doc
  (the fresh-operand free census (commit history, 2026-12-08))
  are each empty (count 0/0), and `git diff
  dc2381982..master` (also `c0b473824..master`) on
  `mojo/middle/comptime.py`, `mojo/middle/coro.py`,
  `mojo/tsolve/` and
  `mojo/backend_gimple/emit_loops.py` is 0 lines. The
  `dc2381982..master` diff over `emit_calls.py`,
  `emit_exprs.py` and `module_gen.py` carries 0 hits for
  `_slit`, `_async_value_api` or `_eci`.
- BinOp-left-drop wall STANDS: the `_eci` presence fix
  (`mojo/middle/comptime.py:2237`) is NOT on the tip or on
  master — HEAD, master and the n542 tip there still read
  `v = bindings.get(node.name)` this round (verified at
  both checks, `git show <rev>:mojo/middle/comptime.py`
  line 2237). At last measure the fix was
  uncommitted-only in the sibling tree; no commit beyond
  `dc2381982` (above) has landed it since. a20n619's
  master-tree probes remain the recorded verdict: corpus
  10/18 identical, `m1/m2/m4/m5/q1/t5/tc` rc0 DIFFERENT
  (BinOp LEFT-operand-drop class) plus `q4 rc=139` tsolve
  SIGSEGV. Subscriptable/unpack remainders stand in the
  same scope — including the latest `_async_value_api`
  None-word subscript site (`module_gen.py:8594-8595`,
  `_aapi = _async_value_api(self, c_name)` /
  `if _aapi is not None:`), unchanged on the tip and on
  master this round, its truthiness fix still queued
  uncommitted in the sibling tree per the brief.
- refuse-multi-slot coro wall STANDS: `DBG53` has 0 hits
  on HEAD, on the n542 tip and on master this round
  (`git grep -n DBG53 <rev> -- '*.py'` wc -l 0/0/0), so the
  DBG53 fix remains uncommitted-only in the sibling tree.
  a20n620's recorded master-tree probes stand: funcs/26
  plus the generator shapes rc1 (coro refuse-multi-slot
  misfire), and the print-separator/`_slit` rc0 family
  (funcs/41/43 DIFFERENT).
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Per the brief, no gb30 build was burned: this is the
explicit skip justification — the walls were re-checked
immediately before the build decision (`03facb367` ==
master, diff on the loci above 0 lines vs `dc2381982`,
n542 tip exactly `dc2381982` with 0 beyond), so a sole
gb30 build from this tree would only re-measure
a20n620's RED (rc0-linked probes DIFFERENT/rc1 on
funcs/26, 41, 43 and corpus 10/18 RED in a20n619) and
could not produce the required `identical` verdicts for
strings/17, 19, 20. No `--no-cache` used anywhere this
round (no cas.py bug is proven). No `identical` claim is
made here for strings/17, 19, 20 on a master-tree binary
at this base, and ancestry alone is not a binary verdict.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n660-*`, at `03facb367`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs:
OK 3` against CPython (peak 0.9 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.5 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet
before this edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files,
90 bare across 46 files, all at or below baseline);
re-run after. No production code touched; no
stdlib/test_gimple delta owed.

Exact closing sequence once the remaining binary walls
clear (re-check ancestry against the then-master FIRST,
before queueing any build; successor lane a20n542 owns
the compiled-output remainders): (1) a20n542 lands its
BinOp `_eci` presence fix, the DBG53/coro
refuse-multi-slot fix, the print-separator/`_slit` fix,
the q4 tsolve fix and the subscriptable/unpack remainders
(incl. the `_async_value_api` truthiness site above)
on master AND records the corpus successor verdict on a
master tree — the emit_loops half of step (1) in prior
rounds is done (`dc2381982`); (2) one sole gb30
fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line (both verified
live this round, part4 present), rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`,
`:1854`, `:1995`, `:2132`, `:2271`, `:2421`, `:2579`,
`:2735`, `:2890`, `:3053`, `:3218`, `:3381`, `:3544`,
`:3711`, `:3877`, `:4048`, `:4102`, `:4235`, `:4387`,
`:4539`, `:4699`, `:4857`, `:5026`, `:5198`, `:5363` and
`:5522`, verified live this round, 32 hits) to name the
bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW. Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n666: emit_loops x13 CLEARED on master (`dc2381982` via `abf8ed030`); remaining binary walls stand — a20n542 tip exactly `dc2381982`, 0 beyond/0 unique, no NEW follow-ons beyond `dc2381982` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n666-gir-selfhost-worklist-part4`, branch
`work/a20n666-gir-selfhost-worklist-part4`, HEAD `35dd82e12`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because the remaining binary walls
stand in successor lane a20n542's scope).

Walls, ancestry-checked FIRST on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; read-only git only
on the sibling branch, sibling tree/processes never
touched, waited on, killed, or built from):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall:
  CLEARED, as briefed. Fix `dc2381982` ("pin `_gen_for_list`
  return -> int") IS an ancestor of HEAD and of master
  (landed via parent interim `abf8ed030`, ancestor verified
  this round). Master later gained `b78cb6562`
  (LAND-globcompiled ADAPT proven-int `is None` fold,
  touching `emit_loops.py` via merge `3a4250f47`):
  `b44d5772e..master -- mojo/backend_gimple/emit_loops.py`
  is now count 3 of 541 commits in that range (`dc2381982`,
  `b78cb6562`, `3a4250f47`), and
  `git diff dc2381982..master -- mojo/backend_gimple/emit_loops.py`
  is 149 lines with 0 hits for `_gen_for_list`, `_slit`,
  `_eci`, `DBG53` or `_async_value_api` — the fold is
  discriminated, not a remaining-family fix (as at the
  a20n665 measure). a20n619's and a20n620's sole gb30 builds
  from master trees linked rc0 — the gcc/link half is
  closed; do not duplicate the fix here.
- n542 follow-ons: NONE beyond `dc2381982`, and NO new
  commits since a20n660. `work/a20n542-gir-selfhost-compiled-output-d`
  resolves to `dc2381982b5ebe3d5723e47668a71eb24facee3c`
  exactly, with 0 commits beyond `dc2381982` and 0 unique
  commits vs master (`master..a20n542` empty); `git log
  ca1272479..master` and `git log dc2381982..master` on the
  compiled-output doc
  (the fresh-operand free census (commit history, 2026-12-08))
  are each empty (count 0/0), and `git diff
  dc2381982..master` (also `c0b473824..master`) on
  `mojo/middle/comptime.py`, `mojo/middle/coro.py` and
  `mojo/tsolve/` is 0 lines each. The
  `dc2381982..master` diff over `emit_calls.py`,
  `emit_exprs.py` and `module_gen.py` carries 0 hits for
  `_slit`, `coro_refuse`, `_eci`, `_async_value_api` or
  `DBG53`.
- BinOp-left-drop wall STANDS: the `_eci` presence fix
  (`mojo/middle/comptime.py:2237`) is NOT on the tip or on
  master — HEAD, master and the n542 tip there still read
  `v = bindings.get(node.name)` this round (verified at
  both checks, `git show <rev>:mojo/middle/comptime.py`
  line 2237). At last measure the fix was
  uncommitted-only in the sibling tree; no commit beyond
  `dc2381982` (above) has landed it since. a20n619's
  master-tree probes remain the recorded verdict: corpus
  10/18 identical, `m1/m2/m4/m5/q1/t5/tc` rc0 DIFFERENT
  (BinOp LEFT-operand-drop class) plus `q4 rc=139` tsolve
  SIGSEGV. Subscriptable/unpack remainders stand in the
  same scope — including the `_async_value_api` None-word
  subscript site (`module_gen.py:8594-8595`,
  `_aapi = _async_value_api(self, c_name)` /
  `if _aapi is not None:`), unchanged on HEAD, the tip and
  master this round (verified at both checks), its
  truthiness fix still queued uncommitted in the sibling
  tree per the brief.
- refuse-multi-slot coro wall STANDS: `DBG53` has 0 hits
  on HEAD, on the n542 tip and on master this round
  (`git grep -n DBG53 <rev> -- '*.py'` wc -l 0/0/0), so the
  DBG53 fix remains uncommitted-only in the sibling tree.
  a20n620's recorded master-tree probes stand: funcs/26
  plus the generator shapes rc1 (coro refuse-multi-slot
  misfire), and the print-separator/`_slit` rc0 family
  (funcs/41/43 DIFFERENT).
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Census refreshed at `35dd82e12`: still ZERO unpaired
`_RuntimeKinded(` writers — four constructor sites by grep
over `mojo/backend_gimple/*.py`: the helper body
`emit_infra.py:10319` (`mark_runtime_kinded_container`
def `:10307`, `class _RuntimeKinded` `:10298`) and the
three paired triples in
`emit_exprs.py::_lower_tuple_literal` (`:14820`, `:14831`,
`:14848`, each immediately followed by
`_word_mark_slot_kinds(t)` + `_word_mark_runtime_kinded(t)`
on the same `t`, read in tree this round), plus 17
`mark_runtime_kinded_container(gen, ...)` calls elsewhere.
Anchors at this HEAD: `_list_repr_fn` `emit_infra.py:10115`,
`_STRUCT_KIND_BYTE` `:10261` (has `'none': 'n'`, still no
`bool`), `_LITERAL_SLOT_KIND_LONG` `emit_exprs.py:14307`
(still no `b`/`n`), `_list_literal_slot_kind` `:13985`,
`is_none_literal_expr` `mojo/middle/exprtypes.py:1013`.

Per the brief, no gb30 build was burned: this is the
explicit skip justification — the walls were re-checked
immediately before the build decision (`35dd82e12` ==
master, diffs on the loci above 0 lines vs `dc2381982`
except the discriminated `emit_loops.py` fold, n542 tip
exactly `dc2381982` with 0 beyond), so a sole gb30 build
from this tree would only re-measure a20n620's RED
(rc0-linked probes DIFFERENT/rc1 on funcs/26, 41, 43 and
corpus 10/18 RED in a20n619) and could not produce the
required `identical` verdicts for strings/17, 19, 20.
No `--no-cache` used anywhere this round (no cas.py bug
is proven). No `identical` claim is made here for
strings/17, 19, 20 on a master-tree binary at this base,
and ancestry alone is not a binary verdict.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n666-*`, at `35dd82e12`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs:
OK 3` against CPython (peak 0.9 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and
`test_gir_selfhost_worklist_part4.py` with `SELFHOST_OUT`
unset FAILS (exit 1, peak 0.0 GB) by design. Ratchet
before this edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files,
90 bare across 46 files, all at or below baseline);
re-run after. No production code touched; no
stdlib/test_gimple delta owed.

Exact closing sequence once the remaining binary walls
clear (re-check ancestry against the then-master FIRST,
before queueing any build; successor lane a20n542 owns
the compiled-output remainders): (1) a20n542 lands its
BinOp `_eci` presence fix, the DBG53/coro
refuse-multi-slot fix, the print-separator/`_slit` fix,
the q4 tsolve fix and the subscriptable/unpack remainders
(incl. the `_async_value_api` truthiness site above)
on master AND records the corpus successor verdict on a
master tree — the emit_loops half of step (1) in prior
rounds is done (`dc2381982`); (2) one sole gb30
fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line (both verified
live this round, part4 present), rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md:465`,
`:1092`, `:1215`, `:1348`, `:1474`, `:1598`, `:1725`,
`:1854`, `:1995`, `:2132`, `:2271`, `:2421`, `:2579`,
`:2735`, `:2890`, `:3053`, `:3218`, `:3381`, `:3544`,
`:3711`, `:3877`, `:4048`, `:4102`, `:4235`, `:4387`,
`:4539`, `:4699`, `:4857`, `:5026`, `:5198`, `:5363`,
`:5522` and `:5709`, verified live this round, 33 hits)
to name the bug and the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW. Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n668: emit_loops x13 CLEARED on master (`dc2381982` via `abf8ed030`); remaining binary walls stand — a20n542 tip exactly `dc2381982`, 0 beyond/0 unique, no NEW follow-ons beyond `dc2381982` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n668-gir-selfhost-worklist-part4-pa`, branch
`work/a20n668-gir-selfhost-worklist-part4-pa`, HEAD `5d2de4ab7`
(a20n667 land; == master at round start, master advanced to
`595379604` mid-round and was re-checked before the build
decision). Verdict: **partial** (ancestry + fresh reference
evidence; binary clause not taken because the remaining
binary walls stand in successor lane a20n542's scope, per
the a20n549 census naming the exact remaining binary half).

Walls, ancestry-checked FIRST on master (`git merge-base
--is-ancestor <h> master`, checked at round start and again
immediately before the build decision; read-only git only
on the sibling branch, sibling tree/processes never
touched, waited on, killed, or built from):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall:
  CLEARED, as briefed. Fix `dc2381982` ("pin `_gen_for_list`
  return -> int") IS an ancestor of HEAD and of master
  (landed via parent interim `abf8ed030`, ancestor verified
  this round). Master's later `emit_loops.py` touch is the
  unrelated proven-int fold `b78cb6562` (via merge
  `3a4250f47`): `b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` is count 3 (`dc2381982`,
  `b78cb6562`, `3a4250f47`), and
  `git diff dc2381982..master -- mojo/backend_gimple/emit_loops.py`
  is 149 lines with 0 hits for `_gen_for_list`, `_slit`,
  `_eci`, `DBG53` or `_async_value_api` — discriminated, not
  a remaining-family fix. a20n619's and a20n620's sole gb30
  builds from master trees linked rc0 — the gcc/link half is
  closed; do not duplicate the fix here.
- n542 follow-ons: NONE beyond `dc2381982`.
  `work/a20n542-gir-selfhost-compiled-output-d` resolves to
  `dc2381982b5ebe3d5723e47668a71eb24facee3c` exactly, with
  0 commits beyond `dc2381982` and 0 unique commits vs
  master (`master..a20n542` empty, at both checks);
  `git log dc2381982..master` on the compiled-output doc
  (the fresh-operand free census (commit history, 2026-12-08))
  is empty (count 0), and `git diff dc2381982..master` on
  `mojo/middle/comptime.py`, `mojo/middle/coro.py` and
  `mojo/tsolve/` is 0 lines. The `dc2381982..master` diff
  over `emit_calls.py`, `emit_exprs.py` and `module_gen.py`
  carries 0 hits for `_slit`, `coro_refuse`, `_eci`,
  `_async_value_api` or `DBG53`.
- BinOp-left-drop wall STANDS: the `_eci` presence fix
  (`mojo/middle/comptime.py:2237`) is NOT on the tip or on
  master — HEAD, master and the n542 tip there still read
  `v = bindings.get(node.name)` this round (verified at
  both checks, `git show <rev>:mojo/middle/comptime.py`
  line 2237). At last measure the fix was
  uncommitted-only in the sibling tree; no commit beyond
  `dc2381982` (above) has landed it since. a20n619's
  master-tree probes remain the recorded verdict: corpus
  10/18 identical, `m1/m2/m4/m5/q1/t5/tc` rc0 DIFFERENT
  (BinOp LEFT-operand-drop class) plus `q4 rc=139` tsolve
  SIGSEGV. Subscriptable/unpack remainders stand in the
  same scope — including the `_async_value_api` None-word
  subscript site (`module_gen.py:8594-8595`,
  `_aapi = _async_value_api(self, c_name)` /
  `if _aapi is not None:`), unchanged on HEAD, the tip and
  master this round (verified at both checks), its
  truthiness fix still queued uncommitted in the sibling
  tree per the brief.
- refuse-multi-slot coro wall STANDS: `DBG53` has 0 hits
  on HEAD, on the n542 tip and on master this round
  (`git grep -n DBG53 <rev> -- '*.py'` wc -l 0/0/0), so the
  DBG53 fix remains uncommitted-only in the sibling tree.
  a20n620's recorded master-tree probes stand: funcs/26
  plus the generator shapes rc1 (coro refuse-multi-slot
  misfire), and the print-separator/`_slit` rc0 family
  (funcs/41/43 DIFFERENT).
- `_mojo_dup` CLEARED, as briefed: fix `f08fd5e7d` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).
- `_fwg_children` landed, as briefed: `1bc63a1c6` is an
  ancestor of master (verified this round, and at the
  pre-decision re-check).

Census refreshed at HEAD `5d2de4ab7`: still ZERO unpaired
`_RuntimeKinded(` writers — four constructor sites by grep
over `mojo/backend_gimple/*.py`: the helper body
`emit_infra.py:10319` (`mark_runtime_kinded_container`
def `:10307`, `class _RuntimeKinded` `:10298`) and the
three paired triples in
`emit_exprs.py::_lower_tuple_literal` (`:14820`, `:14831`,
`:14848`, each immediately followed by
`_word_mark_slot_kinds(t)` + `_word_mark_runtime_kinded(t)`
on the same `t`), plus 17 `mark_runtime_kinded_container(gen, ...)`
calls elsewhere (grep count excluding the def, this round).
Anchors at this HEAD: `_list_repr_fn` `emit_infra.py:10115`,
`_STRUCT_KIND_BYTE` `:10261` (has `'none': 'n'`, still no
`bool`), `_LITERAL_SLOT_KIND_LONG` `emit_exprs.py:14307`
(still no `b`/`n`), `_list_literal_slot_kind` `:13985`,
`is_none_literal_expr` `mojo/middle/exprtypes.py:1013`.
The int64-cast locus pin (`myinterpreter.py:8119`
`class_name: str`, a20n470) is present at this HEAD.

Per the brief, no gb30 build was burned: this is the
explicit skip justification — the walls were re-checked
immediately before the build decision (n542 tip exactly
`dc2381982` with 0 beyond/0 unique vs master `595379604`,
diffs on the loci above 0 lines vs `dc2381982` except the
discriminated `emit_loops.py` fold), so a sole gb30 build
from this tree would only re-measure a20n620's RED
(rc0-linked probes DIFFERENT/rc1 on funcs/26, 41, 43 and
corpus 10/18 RED in a20n619) and could not produce the
required `identical` verdicts for strings/17, 19, 20.
No `--no-cache` used anywhere this round (no cas.py bug
is proven). No `identical` claim is made here for
strings/17, 19, 20 on a master-tree binary at this base,
and ancestry alone is not a binary verdict.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n668-*`, at `5d2de4ab7`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs:
OK 3` against CPython (peak 0.8 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); `test_is_instance_arg_typing.py` PASS
(peak 0.1 GB, the int64-cast locus pin);
`test_gir_selfhost_worklist_part4_part3_part1.py` PASS
(peak 0.0 GB); `test_gir_selfhost_worklist_part4_part3_part2.py`
PASS 4/4 (peak 0.0 GB);
`test_gir_selfhost_worklist_part4_part4.py` PASS all
(peak 0.1 GB);
`test_gir_selfhost_worklist_part4_part1.py --pins` PASS
(peak 0.0 GB); and both main tests with `SELFHOST_OUT`
unset FAIL (exit 1, peak 0.0 GB) by design —
`test_gir_selfhost_worklist_part4.py` and
`test_gir_selfhost_worklist_part4_part3.py`. Ratchet
before this edit: `python3 tools/dangling_doc_refs.py
--ratchet` rc=0 (539 `bugs/`-prefixed across 130 files,
90 bare across 46 files, all at or below baseline);
re-run after. No production code touched; no
stdlib/test_gimple delta owed.

Exact closing sequence once the remaining binary walls
clear (re-check ancestry against the then-master FIRST,
before queueing any build; successor lane a20n542 owns
the compiled-output remainders): (1) a20n542 lands its
BinOp `_eci` presence fix, the DBG53/coro
refuse-multi-slot fix, the print-separator/`_slit` fix,
the q4 tsolve fix and the subscriptable/unpack remainders
(incl. the `_async_value_api` truthiness site above)
on master AND records the corpus successor verdict on a
master tree — the emit_loops half of step (1) in prior
rounds is done (`dc2381982`); (2) one sole gb30
fleet-form build from that tree, absolute out dir, no
nested memcap / sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) trivial
`print(1)` probe `identical` first, then probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line (both verified
live this round, part4 present), rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`
33 hits verified live this round) to name the bug and
the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW. Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n673: emit_loops x13 CLEARED on master (`dc2381982` via `abf8ed030`); n542 tip MOVED to `1d3fba2a5` but NOT on master, 0 successors, remaining walls stand on master — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n673-gir-selfhost-worklist-part4`, branch
`work/a20n673-gir-selfhost-worklist-part4`, HEAD `c6cba2175`
(== master at round start and at the pre-decision re-check;
`c6cba2175` is the a20n672 land). Verdict: **partial**
(ancestry + fresh reference evidence; binary clause not
taken because the remaining binary walls stand on master
in successor lane a20n542's scope).

Ancestry FIRST (read-only git only; sibling tree/processes
never touched, waited on, killed, or built from; checked
at round start and again immediately before the build
decision): `1d3fba2a5` (n542's three erased-None loci:
BinOp fold, refuse pass, tsolve `mul_of`) is **NOT** an
ancestor of master (`git merge-base --is-ancestor` NO).
`work/a20n542-gir-selfhost-compiled-output-d` resolves to
`1d3fba2a5515b2b2dbedc1e9065c4fd6d09f0146` exactly — the
tip MOVED from `dc2381982` (a20n668) to `1d3fba2a5` (parent
`dc2381982`), with **0 commits beyond `1d3fba2a5`** on that
branch, 1 unique commit vs master (`master..1d3fba2a5`
count 1), and no successor anywhere: `git rev-list --all
--children` lists `1d3fba2a5` with no children, and no
other ref contains it. Against its merge-base `dc2381982`
the commit is exactly `comptime.py`/`coro.py`/
`tsolve/solve.py` +46/-8. Per the brief it is committed on
the sibling branch but not landed on master (parent lands
it when n542's build7 round completes: the subscript
`_aapi` truthiness fix in-tree awaiting build7, then
test_gimple + compile_stdlib + recount + doc Status) —
an unlanded sibling commit, verified identical only on
its own build6, is not a master-tree verdict.

Walls on master (HEAD `c6cba2175` == master at both
checks; `git diff dc2381982..master` on
`mojo/middle/comptime.py`, `mojo/middle/coro.py` and
`mojo/tsolve/` is 0 lines):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall:
  CLEARED, as briefed. Fix `dc2381982` ("pin `_gen_for_list`
  return -> int") IS an ancestor of HEAD and of master
  (via parent interim `abf8ed030`). Master's later
  `emit_loops.py` touch is the unrelated proven-int fold
  `b78cb6562` (via merge `3a4250f47`): `b44d5772e..master
  -- mojo/backend_gimple/emit_loops.py` is count 3
  (`dc2381982`, `b78cb6562`, `3a4250f47`), and
  `git diff dc2381982..master --
  mojo/backend_gimple/emit_loops.py` is 149 lines with
  0 hits for `_gen_for_list`, `_slit`, `_eci`, `DBG53` or
  `_async_value_api` — discriminated, not a
  remaining-family fix. Do not duplicate the fix here.
- `_eci` bindings.get wall STANDS on master:
  `mojo/middle/comptime.py:2237` still reads
  `v = bindings.get(node.name)` (no presence test). The
  `1d3fba2a5` tip replaces it with a presence test, but
  that commit is not on master (above). a20n619's
  master-tree probes remain the recorded verdict: corpus
  10/18 identical, `m1/m2/m4/m5/q1/t5/tc` rc0 DIFFERENT
  (BinOp LEFT-operand-drop class) plus `q4 rc=139`.
- coro `callee is not None` wall STANDS on master:
  `mojo/middle/coro.py:1736` and `:1744` still read
  `if callee is not None:` (`1d3fba2a5` changes both to
  truthiness, unlanded). a20n620's recorded probes stand:
  funcs/26 plus the generator shapes rc1 (refuse
  misfire).
- tsolve `rep is not None` wall STANDS on master:
  `mojo/tsolve/solve.py:352` and `:356` still read
  `if rep is not None:` (`1d3fba2a5` changes both to
  truthiness, unlanded).
- print-separator/`_slit` rc0 family STANDS (funcs/41/43
  DIFFERENT in a20n620): `git diff dc2381982..master`
  over `emit_calls.py`, `emit_exprs.py` and
  `module_gen.py` carries 0 hits for `_slit`,
  `_async_value_api`, `_aapi`, `coro_refuse` or `DBG53`,
  and no such fix is in the committed `1d3fba2a5` tip
  (its diff touches only the three files above).
- subscriptable/unpack wall STANDS on master, including
  `mojo/backend_gimple/module_gen.py:8594-8595`
  (`_aapi = _async_value_api(self, c_name)` /
  `if _aapi is not None:`), unchanged on HEAD, on master
  and in the committed `1d3fba2a5` tip this round; its
  truthiness fix is per the brief still in-tree awaiting
  n542 build7, not committed on any ref.
- `_mojo_dup` CLEARED and `_fwg_children` landed, as
  briefed in prior rounds (ancestors of master).

Per the brief, no gb30 build was burned: this is the
explicit skip justification — ancestry and the loci were
re-checked immediately before the build decision
(`c6cba2175` == master, `1d3fba2a5` NOT an ancestor, tip
exactly `1d3fba2a5` with 0 successors, old forms at every
locus above on master, subscript/print-sep loci absent
even from the committed successor tip), so a sole gb30
build from this tree would only re-measure a20n620's RED
(rc0-linked probes DIFFERENT/rc1 on funcs/26, 41, 43 and
corpus 10/18 RED in a20n619) and could not produce the
required `identical` verdicts for strings/17, 19, 20.
No `--no-cache` used anywhere this round (no cas.py bug
is proven). No `identical` claim is made here for
strings/17, 19, 20 on a master-tree binary at this base.

Census refreshed at `c6cba2175`: still ZERO unpaired
`_RuntimeKinded(` writers — four constructor sites by
grep over `mojo/backend_gimple/*.py`: the helper body
`emit_infra.py:10319` (`mark_runtime_kinded_container`
def `:10307`, `class _RuntimeKinded` `:10298`) and the
three paired triples in
`emit_exprs.py::_lower_tuple_literal` (`:14820`, `:14831`,
`:14848`, each immediately followed by
`_word_mark_slot_kinds(t)` + `_word_mark_runtime_kinded(t)`
on the same `t`, read in tree this round), plus 17
`mark_runtime_kinded_container(gen, ...)` calls elsewhere.
Anchors at this HEAD: `_list_repr_fn` `emit_infra.py:10115`,
`_STRUCT_KIND_BYTE` `:10261` (has `'none': 'n'`, still no
`bool`), `_LITERAL_SLOT_KIND_LONG` `emit_exprs.py:14307`
(still no `b`/`n`), `_list_literal_slot_kind` `:13985`,
`is_none_literal_expr` `mojo/middle/exprtypes.py:1013`.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n673-*`, at `c6cba2175`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs:
OK 3` against CPython (peak 0.8 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and `test_gir_selfhost_worklist_part4.py`
with `SELFHOST_OUT` unset FAILS (exit 1, peak 0.0 GB) by
design. Ratchet before this edit:
`python3 tools/dangling_doc_refs.py --ratchet` rc=0
(539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once the remaining binary walls
clear on master (re-check ancestry against the
then-master FIRST, before queueing any build; successor
lane a20n542 owns the compiled-output remainders):
(1) the parent lands `1d3fba2a5` and its build7 successor
(subscript `_aapi` truthiness fix, then test_gimple +
compile_stdlib + recount + doc Status per the brief) on
master, the print-separator/`_slit` and
subscriptable/unpack remainders are cleared there, and
the corpus successor verdict is recorded on a master
tree — the emit_loops half of step (1) in prior rounds
is done (`dc2381982`); (2) one sole gb30 fleet-form build
from that tree, absolute out dir, no nested memcap /
sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`GIR_selfhost_worklist.md:1` SPLIT line (both verified
live this round, part4 present), rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`
34 hits verified live this round) to name the bug and
the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW. Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n678: emit_loops x13 CLEARED on master (`dc2381982` via `abf8ed030`); n542 tip exactly `1d3fba2a5` but NOT on master, 0 successors/NEW, remaining walls stand on master `ff6bb96ca` — fresh gb8 reference half PASS, NO gb30 burned, doc stays)

Lane `a20n678-gir-selfhost-worklist-part4`, branch
`work/a20n678-gir-selfhost-worklist-part4`, HEAD `ff6bb96ca`
(== master at round start and at the pre-decision re-check).
Verdict: **partial** (ancestry + fresh reference evidence;
binary clause not taken because the remaining binary walls
stand on master in successor lane a20n542's scope).

Ancestry FIRST (read-only git only; sibling tree/processes
never touched, waited on, killed, or built from; checked
at round start and again immediately before the build
decision): `1d3fba2a5` (n542's three erased-None loci:
BinOp fold q1/t5, refuse pass x104, tsolve q4) is **NOT**
an ancestor of master or of HEAD
(`git merge-base --is-ancestor` NO/NO).
`work/a20n542-gir-selfhost-compiled-output-d` resolves to
`1d3fba2a5515b2b2dbedc1e9065c4fd6d09f0146` exactly (parent
`dc2381982`), with **0 commits beyond `1d3fba2a5`**, 1
unique commit vs master (`master..1d3fba2a5` count 1), no
children (`git rev-list --all --children` lists it alone),
and no other ref contains it (`git branch --contains`
names only `work/a20n542-gir-selfhost-compiled-output-d`).
No NEW commit exists beyond it. Against its parent
`dc2381982` the commit is exactly `comptime.py`/`coro.py`/
`tsolve/solve.py` +46/-8. Per the brief it is committed on
the sibling branch but NOT landed on master at last
measure (parent lands it when n542's build7 round
completes: subscript `_aapi` truthiness fix in-tree
awaiting build7, then test_gimple + compile_stdlib +
recount + doc Status) — an unlanded sibling commit,
verified identical only on its own build6, is not a
master-tree verdict.

Walls on master (HEAD `ff6bb96ca` == master at both
checks; `git diff dc2381982..master` on
`mojo/middle/comptime.py`, `mojo/middle/coro.py` and
`mojo/tsolve/` is 0 lines):

- emit_loops x13 `char *`<-`int64_t` Wint-conversion wall:
  CLEARED, as briefed. Fix `dc2381982` ("pin `_gen_for_list`
  return -> int") IS an ancestor of HEAD and of master
  (via parent interim `abf8ed030`, both verified this
  round). Master's later `emit_loops.py` touch is the
  unrelated proven-int fold `b78cb6562` (via merge
  `3a4250f47`): `b44d5772e..master --
  mojo/backend_gimple/emit_loops.py` is count 3
  (`dc2381982`, `b78cb6562`, `3a4250f47`), and
  `git diff dc2381982..master --
  mojo/backend_gimple/emit_loops.py` is 149 lines with
  0 hits for `_gen_for_list`, `_slit`, `_eci`, `DBG53` or
  `_async_value_api` — discriminated, not a
  remaining-family fix. Do not duplicate the fix here.
- `_eci` bindings.get wall STANDS on master:
  `mojo/middle/comptime.py:2237` still reads
  `v = bindings.get(node.name)` (no presence test). The
  `1d3fba2a5` tip replaces it with a presence test, but
  that commit is not on master (above). a20n619's
  master-tree probes remain the recorded verdict: corpus
  10/18 identical, `m1/m2/m4/m5/q1/t5/tc` rc0 DIFFERENT
  (BinOp LEFT-operand-drop class) plus `q4 rc=139`.
- coro `callee is not None` wall STANDS on master:
  `mojo/middle/coro.py:1736` and `:1744` still read
  `if callee is not None:` (`1d3fba2a5` changes both to
  truthiness, unlanded). a20n620's recorded probes stand:
  funcs/26 plus the generator shapes rc1 (refuse
  misfire).
- tsolve `rep is not None` wall STANDS on master:
  `mojo/tsolve/solve.py:352` and `:356` still read
  `if rep is not None:` (`1d3fba2a5` changes both to
  truthiness, unlanded).
- print-separator/`_slit` rc0 family STANDS (funcs/41/43
  DIFFERENT in a20n620): `git diff dc2381982..master`
  over `emit_calls.py`, `emit_exprs.py` and
  `module_gen.py` carries 0 hits for `_slit`,
  `_async_value_api`, `_aapi`, `coro_refuse` or `DBG53`,
  and no such fix is in the committed `1d3fba2a5` tip
  (its diff touches only the three files above).
- subscriptable/unpack wall STANDS on master, including
  `mojo/backend_gimple/module_gen.py:8594-8595`
  (`_aapi = _async_value_api(self, c_name)` /
  `if _aapi is not None:`), unchanged on HEAD, on master
  and in the committed `1d3fba2a5` tip this round; its
  truthiness fix is per the brief still in-tree awaiting
  n542 build7, not committed on any ref.
- `_mojo_dup` CLEARED (`f08fd5e7d` ancestor of master)
  and `_fwg_children` landed (`1bc63a1c6` ancestor of
  master), verified this round and at the re-check.

Per the brief, no gb30 build was burned: this is the
explicit skip justification — ancestry and the loci were
re-checked immediately before the build decision
(`ff6bb96ca` == master, `1d3fba2a5` NOT an ancestor, tip
exactly `1d3fba2a5` with 0 successors/NEW, old forms at
every locus above on master, subscript/print-sep loci
absent even from the committed successor tip), so the
brief's landed-and-cleared condition for the sole gb30
build is false on both counts and a gb30 from this tree
would only re-measure a20n620's RED (rc0-linked probes
DIFFERENT/rc1 on funcs/26, 41, 43 and corpus 10/18 RED
in a20n619) and could not produce the required
`identical` verdicts for strings/17, 19, 20.
No `--no-cache` used anywhere this round (no cas.py bug
is proven). No `identical` claim is made here for
strings/17, 19, 20 on a master-tree binary at this base.

Census refreshed at `ff6bb96ca`: still ZERO unpaired
`_RuntimeKinded(` writers — four constructor sites by
grep over `mojo/backend_gimple/*.py`: the helper body
`emit_infra.py:10319` (`mark_runtime_kinded_container`
def `:10307`, `class _RuntimeKinded` `:10298`) and the
three paired triples in
`emit_exprs.py::_lower_tuple_literal` (`:14820`, `:14831`,
`:14848`, each immediately followed by
`_word_mark_slot_kinds(t)` + `_word_mark_runtime_kinded(t)`
on the same `t`, read in tree this round), plus 17
`mark_runtime_kinded_container(gen, ...)` calls elsewhere.
Anchors at this HEAD: `_list_repr_fn` `emit_infra.py:10115`,
`_STRUCT_KIND_BYTE` `:10261` (has `'none': 'n'`, still no
`bool`), `_LITERAL_SLOT_KIND_LONG` `emit_exprs.py:14307`
(still no `b`/`n`), `_list_literal_slot_kind` `:13985`,
`is_none_literal_expr` `mojo/middle/exprtypes.py:1013`.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n678-*`, at `ff6bb96ca`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs:
OK 3` against CPython (peak 0.9 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and `test_gir_selfhost_worklist_part4.py`
with `SELFHOST_OUT` unset FAILS (exit 1, peak 0.0 GB) by
design. Ratchet before this edit:
`python3 tools/dangling_doc_refs.py --ratchet` rc=0
(539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after. No
production code touched; no stdlib/test_gimple delta owed.

Exact closing sequence once the remaining binary walls
clear on master (re-check ancestry against the
then-master FIRST, before queueing any build; successor
lane a20n542 owns the compiled-output remainders):
(1) the parent lands `1d3fba2a5` and its build7 successor
(subscript `_aapi` truthiness fix, then test_gimple +
compile_stdlib + recount + doc Status per the brief) on
master, the print-separator/`_slit` and
subscriptable/unpack remainders are cleared there, and
the corpus successor verdict is recorded on a master
tree — the emit_loops half of step (1) in prior rounds
is done (`dc2381982`); (2) one sole gb30 fleet-form build
from that tree, absolute out dir, no nested memcap /
sibling / CAS binary, no `--no-cache`:
`python3 tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <abs-out>`; (3) probes
strings/17, 19, 20 all `identical` (required, not merely
build-green) with `mojo_repr_list_kinds (` counts 1/2/4,
plus `SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`bugs/focus/GIR_selfhost_worklist.md:1` SPLIT line (both
verified live this round, part4 present), rewrite inbound
citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`
35 hits verified live this round) to name the bug and
the closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW. Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results alone.

## Status (2026-12-15, a20n685: n542 erased-None stack ancestry YES on master; fresh gb8 reference half PASS; sole gb30 build RED at `658b42fd0` on the 11-error wall n683 owns — probes not runnable, doc stays)

Lane `a20n685-gir-selfhost-worklist-part4`, branch
`work/a20n685-gir-selfhost-worklist-part4`, HEAD `658b42fd0`
(== master at round start; master moved during the round to
`67e1d27a8` — the `HEAD..master` diff is 3 bug-doc deletions,
no compiled path — and ancestry was re-checked against that
tree at conclusion). Verdict: **partial** (ancestry + fresh
reference evidence + sole-build measurement; binary clause
blocked by the build wall below, owned by successor lane
a20n683; do not burn a second gb30 from this lane).

Ancestry FIRST (read-only git, `git merge-base
--is-ancestor`, checked at round start and again at
conclusion against master `67e1d27a8`): the n542
erased-None stack IS on master — `7489e4820` (parent merge,
Priority1+2) YES, `1d3fba2a5` (BinOp fold q1/t5, refuse
pass x104, tsolve q4) YES, `6a561f16a` (subscript `_aapi`
truthiness) YES, `dc2381982` (emit_loops) YES; each also an
ancestor of HEAD. Per the brief the corpus on that stack
reads 124/314 identical (rc 294/17/3), 13/18 funcs, with
remainders (unpack x5, AttributeError group x6, cpp_async
Ex_show segv x3 funcs_19/20/22, rc0-diff remainder ~170
incl. print-separator/`_slit` funcs/41/43, singles x5)
owned by successor lane a20n683's compiled-output doc.
That corpus verdict is n542/n683's record, not re-measured
here; the a20n678 `1d3fba2a5`-not-on-master wall is
superseded by the YES answers above.

Fresh reference half this round (each `tools/memslot.py
--gb 8 --minutes 60`, `--label a20n685-*`, at `658b42fd0`):
`tools/pydiff.py` over strings/17, 19, 20 `3 programs:
OK 3` against CPython (peak 0.8 GB, exit 0);
`test_gimple_list_repr_precedence.py` PASS (peak 0.0 GB);
`test_rowless_list_repr.py` PASS (peak 0.2 GB);
`test_ptr_registry.py --group kinds_table` 4/4 PASS
(peak 0.6 GB); and `test_gir_selfhost_worklist_part4.py`
with `SELFHOST_OUT` unset FAILS (exit 1, peak 0.0 GB) by
design. Ratchet before this edit:
`python3 tools/dangling_doc_refs.py --ratchet` rc=0
(539 `bugs/`-prefixed across 130 files, 90 bare across
46 files, all at or below baseline); re-run after.
No production code touched; no stdlib/test_gimple delta
owed. This lane's edits stay in `bugs/focus/**`.

Sole fleet-form gb30 build (`python3 tools/memslot.py
--gb 30 --minutes 240 --label a20n685-build -- python3
tools/selfhost_probe.py build <abs-out>`, no nested
memcap beyond memslot's own ceiling, no sibling/CAS
binary, no `--no-cache`): memslot waited (`84.0 of 96.0
in use, 1 ahead in line`), then **exit 1 (`BUILD_RC=1`),
peak 17.0 GB, `build failed`, no `mojo_selfhost`
produced** (out dir empty). Verbatim, the 11 gcc errors
(source-echo lines excluded):

- `mojo/middle/loops_shared.py:801:7: error: conflicting types for 'mojo_middle_coro__ParamFlow_use_ok'; have '_Bool(_ParamFlow *, FunctionDef *, char *, MojoSet *)'`
- `mojo/middle/coro.py:1971:16: error: conflicting types for 'mojo_middle_coro__ParamFlow_use_ok'; have '_Bool(_ParamFlow *, FunctionDef *, char *, MojoSet *)'` — both with note `gimple_codegen.py:315:14: note: previous declaration of 'mojo_middle_coro__ParamFlow_use_ok' with type '_Bool(_ParamFlow *, int64_t,  char *, MojoSet *)'`
- `myinterpreter.py:4443:56: error: passing argument 3 of 'myinterpreter_Interpreter_invoke' makes pointer from integer without a cast [-Wint-conversion]`
- `myinterpreter.py:4443:62: error: passing argument 4 of 'myinterpreter_Interpreter_invoke' makes pointer from integer without a cast [-Wint-conversion]`
- `myinterpreter.py:8788:62: error: passing argument 3 of 'myinterpreter_Interpreter_invoke' makes pointer from integer without a cast [-Wint-conversion]`
- `myinterpreter.py:8788:69: error: passing argument 4 of 'myinterpreter_Interpreter_invoke' makes pointer from integer without a cast [-Wint-conversion]`
- `myinterpreter.py:12073:60: error: passing argument 3 of 'myinterpreter_Interpreter_invoke' makes pointer from integer without a cast [-Wint-conversion]`
- `myinterpreter.py:12073:68: error: passing argument 4 of 'myinterpreter_Interpreter_invoke' makes pointer from integer without a cast [-Wint-conversion]`
- `myinterpreter.py:12081:60: error: passing argument 3 of 'myinterpreter_Interpreter_invoke' makes pointer from integer without a cast [-Wint-conversion]`
- `myinterpreter.py:12081:68: error: passing argument 4 of 'myinterpreter_Interpreter_invoke' makes pointer from integer without a cast [-Wint-conversion]` — the eight invoke rows with notes `fire.py:7987:74: note: expected 'MojoList *' but argument is of type 'int64_t'` (entries 3/5/7/9 argument 3) and `fire.py:7987:86: note: expected 'MojoDict *' but argument is of type 'int64_t'` (argument 4)
- `myinterpreter.py:12201:71: error: passing argument 3 of 'myinterpreter_Interpreter__bind_bracket_comptime' makes pointer from integer without a cast [-Wint-conversion]`, note `fire.py:8019:90: note: expected 'MojoList *' but argument is of type 'int64_t'`

Per successor lane a20n683's heads-up this round, this
is the same wall it measured from-tree at HEAD
(pre-existing since parent merge `7489e4820`):
`mojo_middle_coro__ParamFlow_use_ok` conflicting types
(stub prototype vs definition) plus pointer-from-integer
in `Interpreter_invoke` / `_bind_bracket_comptime` at
`myinterpreter.py:4443/8788/12073/12081/12201`; n683 is
tracing it via a reference dump-full and fixing the
registrations at arm level in its lane. Do not duplicate
that fix here, and no second gb30 was burned after this
failure.

Process note, for build-count honesty: before the fleet
build, a mistyped probe (`tools/selfhost_probe.py build
--help`, out_dir=`--help`, no memslot reservation) started
an unreserved python-phase run; identified by ps tree
(bash 76706 / python 76712, sibling a20n683 build
untouched) and SIGTERM-killed by exact pid 76712 at ~2
min (RSS 2.5 GB, no gcc stage reached, no binary), its
empty `--help` dir removed. The gb30 above is this
lane's sole reserved fleet-form build.

Probes strings/17, 19, 20 therefore could not be taken
this round (no binary); no `identical` claim is made
here, and build-green alone would not suffice in any
case. Exact closing sequence (re-check ancestry against
the then-master FIRST, before queueing any build):
(1) a20n683 lands its 11-error registrations fix on
master (and its compiled-output remainders above);
(2) one sole gb30 fleet-form build from that tree,
absolute out dir, no nested memcap / sibling / CAS
binary, no `--no-cache`: `python3 tools/memslot.py
--gb 30 --minutes 240 -- python3 tools/selfhost_probe.py
build <abs-out>`; (3) probes strings/17, 19, 20 all
`identical` (required, not merely build-green) with
`mojo_repr_list_kinds (` counts 1/2/4, plus
`SELFHOST_OUT=<abs-out> python3
test_gir_selfhost_worklist_part4.py` PASS; (4) only then
delete this doc in the same commit, drop its
`bugs/hard/README.md:18` row and its token in the parent
`bugs/focus/GIR_selfhost_worklist.md:1` SPLIT line (both
verified live this round, part4 present), rewrite
inbound citations (incl.
`CODEGEN_selfhost_stage2_attributeerror_comptimevar_node.md`
— recount live at closing) to name the bug and the
closing commit, and run
`python3 tools/dangling_doc_refs.py --ratchet` to
zero-NEW. Disposition: doc STAYS, citers untouched; no
`tools/suite.py` registration names this doc (grep count
0 this round). This doc must not be deleted on
reference-path results or on a green build alone.
