SPLIT: GIR_selfhost_worklist-part4-part1, GIR_selfhost_worklist-part4-part2, GIR_selfhost_worklist-part4-part3, GIR_selfhost_worklist-part4-part4, GIR_selfhost_worklist-part4-part5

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
(landed `8c3188e35`). Remaining compiled-path suspect, owned by
`GIR_selfhost_worklist-part4-part3-part3` (parked in `bugs/xhard/`): the raw-name
`_bool_valued` lookups in `is_python_bool_expr` (`exprtypes.py` ~1080, ~1128) and the
record side in `emit_stmts.py::_record_bool_valued` (~523) still key by the raw name
where neighbouring arms use `_as_str`. Unmeasured without a self-host build; do not
re-fix it from this doc.

Still not proven: the self-hosted probe over strings/17, 19, 20
(`test_gir_selfhost_worklist_part4.py`) needs a built binary — the integrator's run,
recorded in the part5 doc. This census is reference-tree evidence only.
