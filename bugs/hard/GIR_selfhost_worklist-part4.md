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

### Tag-loss sites (recorded, file and function)

Where `_RuntimeKinded` is SET in the reference (the placeholder `_struct_slot_kinds[t] = _RuntimeKinded([...])`):
- `mojo/backend_gimple/emit_exprs.py::_lower_list_literal` — box-word arm and not-provably-int arm
  (part 1); the shared `_append_container_word_element` (part 1, list and tuple).
- `mojo/backend_gimple/emit_exprs.py::_lower_tuple_literal` — box-word, `None`-literal and
  not-provably-int arms (part 2).
- `mojo/backend_gimple/emit_resolve.py` — the only two sites that pair the placeholder with
  `gen._word_mark_runtime_kinded(res)` (lines ~6424, ~6436): the precedent.
- Other writers, unpaired (part 4 census, 23 `_RuntimeKinded(` occurrences over `mojo/backend_gimple/`,
  re-mapped to enclosing function 2026-12-11; line numbers as of that date):
  - `emit_calls.py`: `_lower_call` (5690, 5749), `_build_per_element_list` (9139), `_lower_named_call` (16623),
    `_slice_slot_kinds` (18529, 18533; called from `_lower_slice` at 18650).
  - `emit_exprs.py`: `_lower_binary_tail` (8662, 9464 — the concat arms).
  - `emit_infra.py`: `_reset_func` (342, `_vpb`), `_generator_to_list` (8490, the tagged-word generator drain).
  - `emit_methods.py`: `_lower_list_method` (8512, kind-mixing `append`).
  - `emit_resolve.py`: `_gen_compr_append` (6422, 6434) — the paired precedent, listed above.
  The `class _RuntimeKinded(list)` definition is `emit_infra.py:9066`; `emit_methods.py:653` and `:5643` are
  comments/docstrings that mention it, not writers.

Where it is DROPPED compiled:
- `mojo/backend_gimple/emit_infra.py::_list_repr_fn` — its `isinstance(gen._struct_slot_kinds.get(rav),
  _RuntimeKinded)` branch is the only route to `mojo_repr_list_kinds` for a container whose
  `_elem_stored` is None. The compiled `_RuntimeKinded([...])` lowers to a sentinel 0 (comment in
  `_list_repr_fn`), so the `isinstance` is False and the value falls through to `_mojo_repr_list`.
  The surviving bit is `FLAG_RUNTIME_KINDED` in `mojo/middle/valueinfo.py`, which the reference
  consults via `gen._word_is_runtime_kinded` and which the unpaired writers above never set.
- `mojo/backend_gimple/emit_infra.py::fold_kinds_may_mix` and `_struct_slot_kind_bytes` — readers that
  `isinstance`-check the tag (part 4).

`b`/`n` byte detection (part 3, not a tag problem):
- `mojo/backend_gimple/emit_exprs.py::_is_none_literal` (`isinstance(e, NoneLiteral)`) and
  `mojo/middle/exprtypes.py::is_python_bool_expr` drive `_list_literal_slot_kind` / `_literal_slot_kinds`.
  Note: a second `_is_none_literal` exists in `mojo/middle/resolve_shared.py`; the two should be
  consolidated when part 3 lands (CLAUDE.md: no parallel implementations).
- `_LITERAL_SLOT_KIND_LONG` (`emit_exprs.py`) and `_STRUCT_KIND_BYTE` (`emit_infra.py`) carry no
  `b`/`n` entries.

Line numbers in the part docs have drifted (e.g. `_list_repr_fn` is now near 8885, not 8954); the
function names above are the stable anchors.
