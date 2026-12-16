# Value-form `list(zip([b'...']))` over a bytes literal mis-reprs

Found 2026-12-15 while fixing `CODEGEN_zip_value_repr_literal` (that fix is
landed; this is the bytes-shaped remainder it measured but did not touch).
Repros via `compile_mojo_to_gimple_exe`, run under
`python3 tools/memslot.py --gb 8 --label <x> -- python3 <mini>`.

```python
print(list(zip([b'a', b'b'])))          # compiled garbage string of the MojoBytes memory, want [(b'a',), (b'b',)]
print(list(zip([b'a', b'b'], [1, 2])))  # same garbage in slot 0, want [(b'a', 1), (b'b', 2)]
```

What works: the variable form (`xs = [b'a', b'b']; print(list(zip(xs)))` ->
`[(b'a',), (b'b',)]`, via `_zip_elem_kind` answering 's' and
`mojo_zip1_kinds`), the for-loop over the same literal zip
(`for x in zip([b'a', b'b'], [1, 2]): print(x)` -> `(b'a', 1)`), and a plain
`print([b'a', b'b'])`.

## Root (measured from the generated C)

- The literal form's elab `_ZipIterator` is instantiated over **String**
  elements (`_ListIter[... String ...]`) and its by-value tuple struct
  declares the field `char * _0`, so a `MojoBytes *` element word travels
  typed as `char *`.
- `_materialize_in_tu_wrapper`'s by-value arm appends each field by its
  declared field type (`mojo_list_append_str_kinded` for `char *`), so the
  pair's slot is recorded kind 'p' and the repr reads the MojoBytes memory
  as a C string. The materialization has no bytes information to do
  otherwise -- the mis-typing is upstream, where the `_ZipIterator`
  Element type is derived from the `[b'...']` literal's element type.

## Next step

1. Find where the elab zip Element type for a list-literal input is computed
   (the `_ListIter[...String...]` instantiation in the generated C is the
   fingerprint) and why a bytes-literal input derives String/`char *`
   instead of the bytes element type the variable form's `_elem_types`
   carries. Make the derivation answer the bytes type there.
2. Quick test: the two repros above through `compile_mojo_to_gimple_exe`,
   exact stdout compare, plus the variable and for-loop forms as guards.
