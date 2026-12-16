# Module-global `it = iter([...])` then `next(it)` fails gcc with pointer-from-int

Found 2026-12-16 while probing bool iterators; reproduces for `Int` too, so
unrelated to the bool iterator stride fix. Repro via
`compile_mojo_to_gimple_exe`:

```python
it = iter([1, 2])
print(next(it))
```

gcc fails:

```
passing argument 1 of '_ListIter_1_T_3_Int_...___next__' makes pointer from
integer without a cast [-Wint-conversion]
expected '_ListIter_..._ *' but argument is of type 'int64_t'
```

The generated C stores the struct pointer into `_root_globals.it` as
`int64_t`, and the later `next(it)` load feeds that raw `int64_t` to the
`__next__(Struct *)` parameter without casting back to the struct pointer.
The same program with a local `it = iter([1, 2])` inside a function compiles
and runs.

## Next step

1. When loading a module-global whose recorded actual type is an in-TU
   iterator struct pointer (or any erased pointer struct), coerce/cast the
   `int64_t` global word back to `_ListIter... *` at the `next()` call site
   (the same `_get_actual_type`/cast path other globals use).
2. Quick test: the program above through `compile_mojo_to_gimple_exe`, exact
   stdout `1\n`.
