# A module-level list refined by a direct `append` still prints its string pointers as ints

**Found:** 2026-12-09 while fixing `CODEGEN_module_level_list_append_typed_as_int_list`.
That bug's fix (a global read takes the live element type, not the store-time snapshot)
does not reach this shape.

## Symptom

```python
seen = []
seen.append(1)
seen.append('a')
print(seen)
```

prints `[1, 4339620200]` (a raw address). CPython prints `[1, 'a']`.

Same with `seen.append(type(1).__name__)` / `seen.append(type('a').__name__)`:
prints two addresses where CPython prints `['int', 'str']`.

## Cause (observed)

`print(seen)` reads the global into a fresh temp (`_lie_global_window`). The temp's
element type is copied from the live `_elem_types[seen]`, which is still the empty
literal's `int64_t` default, because the append refines the element type of its
RECEIVER TEMP, not of the global's name: `emit_methods.py`'s `append` path calls
`_elem_put(gen, ov, 'char *')` with `ov` being the read-back temp. So the name never
learns the list now holds `char *`, and `print` takes `mojo_repr_list_ints`.

## Expected

An append to a module-level list refines the element type the NEXT read of that
global sees, exactly as the lambda-append case now does.

## Next step

Make the append path record the refinement on the global name when its receiver is a
module-global read. The receiver is an `IdentExpr` that is not in `gen.var_types` and
is in `gen._global_var_types`. The append method (`emit_methods.py`, the `method ==
'append'` branch, all of its `_elem_put(gen, ov, ...)` sites: `char *`, `double`,
bool, int) needs a single helper that writes both `ov` and the global name, so the
branches cannot drift. Do NOT simply write `_elem_types[name]` for any local with that
name: the table is per function and a same-named local is a different list.

Test: add `seen.append(1); seen.append('a'); print(seen)` to `CASES` in
`test_rowless_list_repr.py` with the expected `[1, 'a']`.
