# `list(enumerate([b'...']))` value form prints the bytes element as a pointer decimal

Found 2026-12-16 while fixing `CODEGEN_zip_bytes_literal_elab_element_type`
(that fix is landed; this is an unrelated PRE-EXISTING defect measured on the
same edge sweep — the same wrongness before and after that fix, the decimals
differing only by ASLR). Repros via `compile_mojo_to_gimple_exe`, run under
`python3 tools/memslot.py --gb 8 --label <x> -- python3 <mini>`; the
interpreter (`python3 fire.py run`) is the parity reference.

```python
print(list(enumerate([b'a', b'b'])))   # compiled [(0, 4309868608), (1, 4309868656)],
                                       # want [(0, b'a'), (1, b'b')]
```

What works: the str value form (`list(enumerate(['a', 'b']))` ->
`[(0, 'a'), (1, 'b')]`), the int value form, and the TWO-target for-loop form
over a bytes list (`for i, v in enumerate([b'a', b'b'])` -> `0 b'a'` /
`1 b'b'`). The single-target for-loop form is separately broken for every
element type — see `CODEGEN_for_enumerate_single_target_binds_index.md`.

## Root (measured from the generated C)

- Both the str and the bytes value forms build each pair the SAME way:
  `mojo_list_get_int` + `mojo_list_append_int` + `mojo_mark_as_tuple`
  (`_lower_builtin_enumerate_value`, `mojo/backend_gimple/emit_calls.py:12116`;
  `_kinded_elem` is False for a uniform literal because the list's element
  type IS recorded — `loop_elem_needs_kinded_read`
  (`mojo/middle/loops_shared.py:388`) answers False when `_elem_types`
  carries it). The pair's slot therefore carries no per-slot kinds row.
- The divergence is the repr SELECTION: the outer list's pair spec is
  `_nested_elem_types[res] = ['int64_t', elem]` (emit_calls.py:12231) — for
  a bytes literal `elem` IS `MojoBytes *` — and `_list_repr_fn`'s pair branch
  (`mojo/backend_gimple/emit_infra.py:10202-10208`) chooses the second
  slot's reader from that spec: double -> `mojo_repr_list_pairs_d`,
  str/`char *` -> `mojo_repr_list_pairs_s`, EVERYTHING ELSE -> the generic
  `mojo_repr_list_pairs`. Measured: the str pair list routes to
  `mojo_repr_list_pairs_s`, the bytes pair list to `mojo_repr_list_pairs`,
  which has no bytes arm for slot 1 and falls to the int fallback — the
  `MojoBytes *` word prints as its decimal address.

## Next step

1. Give the pair repr a bytes answer. Two candidate shapes, measure which
   the area prefers: a `mojo_repr_list_pairs_b` runtime variant (slot 1 read
   through the bytes renderer when the spec's second slot `is_bytes`), or
   routing a bytes-valued pair spec to a kinds-aware helper that reads each
   pair slot by its own kind (the pairs carry no kinds row of their own —
   the helper would have to take the spec's slot types, not the row). Check
   whether the zip value form's materialized pairs need the same arm (the
   elab zip path records kinded slots per pair, so it may already be exact —
   measure before duplicating).
2. Quick test: the repro above plus the str/int value-form guards through
   `compile_mojo_to_gimple_exe`, exact stdout compare, and the two-target
   for-loop guard.