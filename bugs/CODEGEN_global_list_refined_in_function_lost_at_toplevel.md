# A global list appended to by a lambda inside a function, printed at module level, still prints addresses

**Found:** 2026-12-09 while fixing `CODEGEN_module_level_list_append_typed_as_int_list`.

## Symptom

```python
def f(cb):
    cb('x')
seen = []
def g():
    global seen
    f(lambda x: seen.append(x))
g()
print(seen)
```

prints `[4330068712]` (a raw address). CPython prints `['x']`.

## Cause (observed)

The lambda's append refines `_elem_types['seen']` to `char *` while `g`'s body is
lowered (`_seed_captured_append_kinds`). Function bodies reset the per-function
element table, so by the module-level `print(seen)` the live record is gone. The read
then falls back to `_global_slot_info['seen']['et']`, which was written at the store
`seen = []` as the empty literal's `int64_t` default and never refined. So
`print` takes `mojo_repr_list_ints`.

(The live-first read added for `CODEGEN_module_level_list_append_typed_as_int_list`
does not help here, because the live record no longer exists at the read.)

## Expected

A refinement made inside any function to a module-global list is visible to a later
module-level read of that global.

## Next step

Persist element-type refinements for module-global names past the function reset. The
cleanest place is the global's snapshot: when a refinement is written to a name that
has a `_global_slot_info` entry, update its `'et'` too. That needs one writer shared
by `_note_global_slot_kinds` (`emit_stmts.py`) and the refinement sites, and it must
not fire for a same-named function LOCAL (check the name is a module global of the
current module, not just that a snapshot exists). Test: the program above, expected
`['x']`, in `test_rowless_list_repr.py`.
