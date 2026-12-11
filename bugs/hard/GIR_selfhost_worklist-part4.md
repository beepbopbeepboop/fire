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
