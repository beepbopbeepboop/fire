# `list(iter([False, True]))` / `next(iter(...))` print bool elements as `0`/`1`

Found 2026-12-16 while testing the `_ListIter[Bool]` stride fix for
`CODEGEN_zip_bool_none_element_kind`. Repros via `compile_mojo_to_gimple_exe`:

```python
print(list(iter([False, True])))   # compiled [0, 1], want [False, True]
def f():
    it = iter([False, True])
    print(next(it))                # compiled 0, want False
    print(next(it))                # compiled 1, want True
f()
```

The values are read correctly (`0`/`1` not wrong booleans), but the bool
kind/format is lost:
- `next(it)` funnels the `_ListIter.__next__` `_Bool` result through an
  `int64_t` temp and `print` takes the int arm.
- `list(<_ListIter>)` consumes the wrapper through `_materialize_in_tu_wrapper`
  (or the generic list-of-iterator arm), appends each element with raw
  `mojo_list_append_int`, and records the materialized list as `int64_t`.
  The elements need the kinded bool append ('b') when the iterator's
  `__next__` return type is `_Bool` (or its source slots carry 'b').

## Next step

1. For `list(iter(list_of_bool))`: in `_materialize_in_tu_wrapper`'s
   non-tuple-by-value arm (and any `list` consumption of `_ListIter`), use
   `mojo_list_append_kinded_bool` for an `_Bool` `__next__` return type and
   record the resulting list element type/kind so its repr renders
   `True`/`False`.
2. For `next(it)` on a bool iterator: keep the `_Bool` result type through the
   `next()` lowering / `print` bool arm.
3. Quick test: the two programs above through `compile_mojo_to_gimple_exe`,
   exact stdout compare.
