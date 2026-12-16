# Module-global `it = iter([...])` read by `next(it)` inside a function

Found 2026-12-16 while testing neighboring shapes for
`CODEGEN_iter_result_module_global_erases_pointer` (fixed in the parent
commit). The top-level shape is fixed; this cross-function shape still fails,
now at run time instead of gcc:

```python
it = iter([1, 2])
def f():
    print(next(it))
f()
```

Through `compile_mojo_to_gimple_exe`, C generation and gcc succeed and the
binary exits 1 with:

```
Unhandled exception: TypeError: object is not an iterator
  ... mojo_raise_type_error ...
  ... mojo_next_word ...
  ... f ...
```

Expected stdout `1\n`.

Why: every function body is lowered before `_toplevel`, so when `f` is
lowered the store `it = iter([1, 2])` has not yet run
`_note_global_store_types` (which records `_actual_types['it'] =
'_ListIter_... *'` from `_intu_prereg_structs`). Without that record the
global read inside `f` stays a plain `int64_t`, `_lc_next_struct_protocol`
cannot resolve a struct receiver, and `next(it)` falls through to
`_lc_next_word_receiver`'s `mojo_next_word`, which rejects the boxed list
iterator pointer. The same ordering gap is noted in
`emit_exprs._lie_global_window`'s function-read comment (for dict-read
gates) and `module_gen._prime_global_slot_kinds` (for slot kinds).

## Next step

1. In the Phase 1.7 module-global pre-scan (`module_gen._phase17_infer_global_type`,
   which runs before function bodies and already has `gen._intu_factory_records`
   populated by `elab_intu.run`), recognise a module-level `CallExpr` whose
   `iter_factory.factory_call_key` has a record returning a struct pointer
   (`rec['wrapper'] is None`, `inner_mangled`) and seed the global's actual
   type (`gen._actual_types[name] = inner_mangled + ' *'`) — or its field type
   if that is the consistent choice — before any function is lowered. The
   generic case for any erased pointer struct in a module-global initialiser
   should follow the same path.
2. Quick test: the program above through `compile_mojo_to_gimple_exe`, exact
   stdout `1\n`, plus the same shape with two `next(it)` calls inside `f`.
