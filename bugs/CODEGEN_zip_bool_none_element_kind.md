# `zip` value form prints bool/None elements as `1`/`0` (both literal and variable forms)

Found 2026-12-15 while fixing `CODEGEN_zip_value_repr_literal`. Repros via
`compile_mojo_to_gimple_exe`, run under
`python3 tools/memslot.py --gb 8 --label <x> -- python3 <mini>`.

```python
print(list(zip([True, False])))   # compiled [(1,), (0,)], want [(True,), (False,)]
print(list(zip([None, None])))    # compiled [(0,), (0,)], want [(None,), (None,)]
xs = [True, False]; print(list(zip(xs)))  # same [(1,), (0,)] -- variable form identical
xs = [None, None];    print(list(zip(xs)))  # same [(0,), (0,)]
```

A tuple literal prints these correctly (`repr((True, 2.5))`,
`repr((None,))` in `tools/pydiff_corpus/strings/20_tuple_repr.py`), so the
loss is specific to how zip picks each pair slot's kind.

## Root pointers

- `TypeLattice.slot_kind_byte` (`mojo/middle/types.py`) has no `_Bool` arm:
  a bool element falls through to 'i', and its docstring records that `None`
  is deliberately not decided there (indistinguishable from 0 once lowered;
  list literals detect it at the expression, `_list_literal_slot_kind`).
- `_zip_elem_kind` (`mojo/backend_gimple/emit_calls.py`) therefore never
  answers 'b' for a bool input, so `mojo_zip1_kinds`/`mojo_zip2_kinds`
  record the pair slots as ints; the >2 chain's `mojo_zip` reclassifies the
  raw 0/1 word as 'i' via `mojo_list_append_word` for the same reason.
- The literal (struct-iterator) form's materialization in
  `_materialize_in_tu_wrapper` appends by declared field type, and a
  `_Bool` field likewise maps to the int append, matching the variable
  form's wrong answer exactly.

## Next step

1. Bool: answer 'b' in `_zip_elem_kind` when the input element type
   `is_bool`, and append `_Bool` tuple fields with
   `mojo_list_append_kinded_bool` in `_materialize_in_tu_wrapper` (the
   `slot_kind_byte` 'i' fallthrough is shared by many consumers -- do not
   change the mapping globally without auditing them).
2. None: detect None elements where the zip call is lowered, the way list
   literals do (`_list_literal_slot_kind`), since no static element type
   carries it.
3. Quick test: the four repros above through `compile_mojo_to_gimple_exe`,
   exact stdout compare, at arities 1, 2 and 3 (the >2 `mojo_zip` chain
   classifies from the source list's boxed words, so verify it too).
