# Value-form `list(zip(...))` over literal lists mis-reprs (and can crash codegen)

Found 2026-12-15 while fixing the zip target-bind defects (statement and
comprehension forms; the value form was out of that doc's scope). All repros
via `compile_mojo_to_gimple_exe` (the `test_gimple_runner` helper),
`python3 tools/memslot.py --gb 8 --label <x> -- python3 <mini>`.

```python
print(list(zip([0, 7])))                    # compiled [(0, 0), (7, 0)], want [(0,), (7,)]
print(list(zip(['a', 'b'])))                # compiled [(4373757200, 0), ...] pointer decimals, want [('a',), ('b',)]
print(list(zip([0.5, 1.5])))                # compiled [(0, 0), (1, 0)], want [(0.5,), (1.5,)]
print(list(zip([0, 7], [10, 20], [100, 200])))  # compiled [(0, 10), (7, 20)], want [(0, 10, 100), (7, 20, 200)]
z = list(zip([0, 7])); print(z)             # CODEGEN CRASH: TypeError '<=' not supported between 'int' and 'list'
```

The variable form works (`xs = [0, 7]; print(list(zip(xs)))` -> `[(0,), (7,)]`,
via `_lower_builtin_zip_n`/`mojo_zip1_kinds`), as does `tuple(zip([0, 7]))`.

## Root pointers (measured by dumping the generated C)

- The literal form lowers through the elab struct-iterator materialization
  (`_ZipIterator<...>` with a `_0` field per input; `__next__` returns a
  by-value tuple struct), not through `_lower_builtin_zip_n`. The built pair
  holds only slot 0 for a 1-input zip.
- `emit_infra.py` (~10504, `_pair_by_value` materialization) records the
  result's pair spec as the tuple struct's field types only when there are
  exactly 2; any other arity defaults to `['int64_t', 'int64_t']`.
- `_list_repr_fn`'s pair branch (emit_infra ~10202) then routes the result to
  `mojo_repr_list_pairs`, whose runtime `_mojo_repr_pairlist`
  (runtime/fire_runtime.c:17562) unconditionally reads slots 0 and 1 of every
  pair -- hence `(0, 0)` for a 1-slot pair and the truncated 3-input print.
- The assigned form crashes earlier: `_elem_types[z]` holds a pair-spec LIST,
  and `_elem_stored` (mojo/middle/types.py:47) hands it to
  `_ptr_slot_in_range` (fire_compiler.py:5373), which compares it with ints.
  `_nested_elem_text` already answers '' for a pair spec; `_elem_stored` does
  not.

## Next step

1. Record the actual field-type list for any arity (not just 2) in the
   `_pair_by_value` materialization, and teach `_list_repr_fn` a len-aware
   route for 1-slot and 3+-slot pair results (the generic repr already walks
   pair lengths; verify per arity).
2. Make `_elem_stored` answer None for a list (pair-spec) value, mirroring
   `_nested_elem_text`, so `z = list(zip(...)); print(z)` compiles.
3. Quick test: the five repros above through `compile_mojo_to_gimple_exe`,
   exact stdout compare (plus the variable form as a guard).
