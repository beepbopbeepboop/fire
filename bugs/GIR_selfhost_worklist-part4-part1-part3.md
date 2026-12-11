# GIR self-host worklist part4, part 1, part 3: route the `_lower_binary_tail` concat-arm `_RuntimeKinded` writers through `mark_runtime_kinded_container`

Split from `GIR_selfhost_worklist-part4-part1` (hard). This part owns the two open-coded
`_RuntimeKinded` pairs in the list-concat arms of `_lower_binary_tail` in
`mojo/backend_gimple/emit_exprs.py`. Sibling parts: `-part1-part1` (`emit_infra.py`,
`emit_methods.py`) and `-part1-part2` (`emit_calls.py`). The literal-lowering sites in
`emit_exprs.py` (tuple, and the list-literal arms the parent doc already converted) are not in
this part.

## Goal

Replace both pairs with a call to `ginf.mark_runtime_kinded_container(gen, X)` (defined in
`mojo/backend_gimple/emit_infra.py`, ~9172). Each pair already has the same three writes in the
same statement block (both sites already carry the slot-kinds mark, so the helper's three writes are
exactly the three writes already there). The three stores touch distinct state, so their order does
not matter; the change is behaviour-identical by construction.

## Sites (measured 2026-12-11)

- `mojo/backend_gimple/emit_exprs.py:8690` — `_t`, inside the `if ginf.fold_kinds_may_mix(gen, _a, _b):`
  arm (slot-kinds 8689, row 8690, runtime mark 8691).
- `mojo/backend_gimple/emit_exprs.py:9493` — `t`, inside the list+list
  `if ginf.fold_kinds_may_mix(gen, lv, rv):` arm (slot-kinds 9492, row 9493, runtime mark 9494),
  immediately before `return 'MojoList *', t`.

Re-check line numbers before editing; this file is large.

## Acceptance

- `grep -n "_RuntimeKinded(" mojo/backend_gimple/emit_exprs.py` shows no constructor call inside
  `_lower_binary_tail`; both arms call `ginf.mark_runtime_kinded_container(gen, <name>)`.
- The `fold_kinds_may_mix` predicates and the comment blocks above each arm are unchanged.

## Done when

`python3 test_gir_selfhost_worklist_part4_part4.py` passes. That file's audit (b) `FUNC_SCOPE`
currently asserts `len(sites) == 2` for `_lower_binary_tail` over the open-coded writers; after this
part the scan finds zero of them, so the assertion must change to require exactly two
`mark_runtime_kinded_container` calls inside `_lower_binary_tail`, and the `seen >= 10` floor
must count those helper calls instead of writers. Do not lower the floor without a replacement.

## Notes

- Do not add a second repr dispatch path.
- The probe (`strings/17`) verification stays with the parent doc; this part does not claim it.
