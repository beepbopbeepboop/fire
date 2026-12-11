SPLIT: the returned-tuple repr route (`repr(f())` where `f` returns `(None,)` printed through `_mojo_repr_list`), fixed in the commit that landed `test_returned_tuple_none_routes_to_kinds`.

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
