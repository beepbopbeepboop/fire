SPLIT: GIR_selfhost_worklist-part4-part1-part1 (landed: emit_infra/emit_methods writers routed through `mark_runtime_kinded_container`, doc deleted), GIR_selfhost_worklist-part4-part1-part3 (landed: `_lower_binary_tail` concat arms routed through the helper, doc deleted)
(part1-part2, the `emit_calls.py` sites, landed 2026-12-11; its doc was deleted with the fix)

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

## Status (2026-12-10, partial)

**Landed:** the tag-writer half of Acceptance.

- `emit_infra.mark_runtime_kinded_container(gen, t)` (beside `_RuntimeKinded`) is the one
  writer of the runtime-kinded tag: it sets the `_struct_slot_kinds` row and both WordFacts
  marks (`FLAG_SLOT_KINDS`, `FLAG_RUNTIME_KINDED`).
- `_lower_list_literal`'s two append-word arms (box word, not-provably-int word) and
  `_append_container_word_element` (shared with tuples) now call it. Before, the two arms set
  the row and `FLAG_SLOT_KINDS` but never `FLAG_RUNTIME_KINDED`, so the compiled compiler's
  `_list_repr_fn` (which only sees the flag) fell through to `_mojo_repr_list`.
- Pinned by `test_gir_selfhost_worklist_part4_part1.py --pins` (no build needed). Both pins
  fail on the pre-fix tree. `test_gimple_list_repr_precedence.py` passes.

**Not landed / not verified:**

- The Done-when probe (`strings/17_str_repr_bool_none` `identical`, and the `.ci` containing
  `mojo_repr_list_kinds (`) has NOT been run. It needs a built self-host dir:
  `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part4_part1.py`. The integrator should
  run it after building. The doc is deleted only once that passes.
- **2026-12-11, landed:** the two open-coded `_RuntimeKinded` pairs in
  `emit_resolve.py::_gen_compr_append` (list comprehension appending a tagged word) now call
  `mark_runtime_kinded_container`. Same three writes in the same order, so generated C is
  unchanged by construction. Pinned by `test_comprehension_append_uses_the_helper` (failed on
  the prior tree, passes now). `test_gimple_list_repr_precedence.py` and the `--pins` run pass.
- **2026-12-11, landed (part1-part2):** all seven open-coded pairs in
  `mojo/backend_gimple/emit_calls.py` now call `ginf.mark_runtime_kinded_container(gen, X)`; the
  file has no `_RuntimeKinded` writer left. Each site was checked for the helper's extra
  `_word_mark_slot_kinds`: four of them (`_ch` in the `itertools.chain` arm, `_res` in
  `fnmatch.filter`, `res` in the mixed-word element append, `t` on a runtime-kinded return)
  already called it on the same name, and the three runtime-kind leaves of `_slice_slot_kinds`
  reach the mark through their ONLY caller, `_lower_slice`, which marks the slice result
  slot-kinded just before calling it -- so the conversion adds no flag at any site and generated
  C is unchanged by construction. Pinned by `test_gir_selfhost_worklist_part4_part4.py` (it now
  requires zero writers AND exactly seven helper calls in `emit_calls.py`; it failed on the
  prior tree), plus two compiled-vs-CPython slice cases in
  `test_container_subscript_static_kinds.py` (`slice_runtime_kinded`, `slice_runtime_kinded_step`).
- Still left: the tuple sites in `_lower_tuple_literal` (~13054, ~13065, ~13082), which belong
  to part 2. The `emit_calls.py` / `emit_exprs.py` (~8682, ~9485) / `emit_infra.py` (~342, ~8536)
  open-coded pairs are not list-literal producers and are not in this part; the `emit_calls.py`
  seven moved to the helper in part1-part2 (2026-12-11), the `emit_infra.py` / `emit_methods.py`
  ones in part1-part1, and the `emit_exprs.py` `_lower_binary_tail` concat arms in
  part1-part3 -- all three sibling parts have now landed and their docs are deleted.
- **Still open (Done-when):** the probe `strings/17_str_repr_bool_none` `identical` check and the
  `.ci` `mojo_repr_list_kinds (` assertion need a built self-host dir (`SELFHOST_OUT`). Not run
  by the worker (heavy); the integrator runs `test_gir_selfhost_worklist_part4_part1.py` after
  building. The doc is deleted in the commit where that passes.
- `_lower_binary_tail`'s list+list and the `emit_calls.py` writers are not list-literal
  producers and are out of this part's scope.
