# GIR self-host worklist part 4, part 1: list-literal `_RuntimeKinded` tag must survive compilation (strings/17)

Split from `GIR_selfhost_worklist-part4` (hard). That doc's claim: containers holding
`None`/`bool` are repr'd by the self-hosted compiler through the generic `_mojo_repr_list`
instead of `mojo_repr_list_kinds`, because the `_RuntimeKinded` list-subclass tag is lost in
the compiled path. This part owns only the LIST-literal producers and only `strings/17`.

## Goal

Make the self-hosted compiler keep the runtime-kinded tag on a list literal built by
`_lower_list_literal`, so `print(str([True, None, False]))` routes through
`mojo_repr_list_kinds` exactly as the reference does.

## Measured (2026-12-10, reference `compile_to_gimple`, traced `_list_repr_fn`)

For `print(str([True, None, False]))` the reference answers `mojo_repr_list_kinds` through
the SECOND branch of `mojo/backend_gimple/emit_infra.py::_list_repr_fn` (~8954),
`isinstance(gen._struct_slot_kinds.get(rav), _RuntimeKinded)`:

- `_word_has_slot_kinds` is True, but `_elem_stored` is None — `_lower_list_literal`
  deliberately does not store an element type for a word literal containing `None`
  (`emit_exprs.py` ~11589), so the first branch cannot fire;
- `_word_is_runtime_kinded` is False — nobody marked it;
- `_struct_slot_kinds[t]` is the `_RuntimeKinded(['int', 'str'])` placeholder written by
  the append-word arms of `_lower_list_literal` (`emit_exprs.py` ~11681 box-word arm,
  ~11697 not-provably-int arm).

Compiled, `_RuntimeKinded([...])` lowers to a sentinel 0 (the comment at
`emit_infra.py` ~8948 says so), the `isinstance` answers False, and the value falls
through to `_mojo_repr_list`. The WordFacts flag (`FLAG_RUNTIME_KINDED`,
`mojo/middle/valueinfo.py` ~85) is the form that survives; only the two sites in
`emit_resolve.py` (~6422, ~6434) pair the placeholder with
`gen._word_mark_runtime_kinded(...)` today.

## Acceptance

- `strings/17_str_repr_bool_none.py` is `identical` under
  `tools/selfhost_probe.py probe <SELFHOST_OUT>` (self-hosted `.ci` == reference `.ci`).
- The self-hosted `.ci` for `str([True, None, False])` calls `mojo_repr_list_kinds`, not
  `_mojo_repr_list`, for that value.
- Every `_RuntimeKinded` assignment in `_lower_list_literal` and in the shared helper
  `_append_container_word_element` (`emit_exprs.py` ~12250, used by list and tuple
  lowerings) is paired with `gen._word_mark_runtime_kinded(t)` on the same value —
  preferably by routing all three sites through ONE helper (beside `_RuntimeKinded`'s
  definition in `emit_infra.py` ~9066) that sets the `_struct_slot_kinds` row and both
  WordFacts marks, instead of three open-coded pairs. Do not add a second repr dispatch
  path beside `_list_repr_fn`.

## Done when

New test `test_gir_selfhost_worklist_part4_part1.py` (added by this part). It runs
`python3 tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/strings/17_str_repr_bool_none.py`,
asserts the verdict for `17_str_repr_bool_none` is `identical` (exit 0), and asserts the
probe's `.ci` contains a `mojo_repr_list_kinds (` call for the `[True, None, False]`
value. Run: `SELFHOST_OUT=<built self-host dir> python3 test_gir_selfhost_worklist_part4_part1.py`.
It fails (not skips) when `SELFHOST_OUT` is unset.

## Notes

- The tuple-literal twin sites are part 2 (`GIR_selfhost_worklist-part4-part2`); the
  shared `_append_container_word_element` helper is owned HERE because `_lower_list_literal`
  reaches it for dict/set elements — part 2 records that it reuses this part's pairing.
- Existing pinned tests to re-read first: `test_gimple_list_repr_precedence.py` (its
  case (c) simulates a compiled-path table miss), `test_ptr_registry.py --group kinds_table`,
  `test_rowless_list_repr.py`. The gap is the tag, not the kinds table.
- Keep the change to the tag writers named above. If the probe shows the compiled `.ci`
  already routes via the first branch for some other shape, do not touch it here.
