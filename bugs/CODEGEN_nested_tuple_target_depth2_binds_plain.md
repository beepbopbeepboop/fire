# `is None` on a depth-2 nested tuple target still answers True for the integer 0

Found 2026-12-15 while fixing bugs/CODEGEN_tuple_slot_is_none_nested (DELETED
with its fix): that fix bound the slots the doc named -- the flat tuple-target
slots of `_gen_for_list`, `_compr_list_loop` and `_zip_bind_slot` -- through the
ONE shared unknown-kind rule (`loops_shared._emit_boxed_slot_bind`: the tagged
read + the boxed/boxed_container/maybe-none marks). This is the same symptom one
nesting level DEEPER, which that doc's scope did not cover. All repros via
`compile_mojo_to_gimple_exe` (the `test_gimple_runner` helper),
`python3 tools/memslot.py --gb 8 --label <x> -- python3 <mini>`.

```python
for (a, b), c in [((0, 1), 2)]:
    print(a is None, c)                          # compiled True 2, want False 2
print([a is None for (a, b), c in [((0, 1), 2)]])  # compiled [True], want [False]
```

Measured identical before and after the tuple-slot fix (the recursion below is
untouched by it), so this is pre-existing. Two shapes at the SAME depth already
work and are the guards:

```python
for (a, b), c in zip([((0, 1), 2)], [10]):
    print(a is None)            # compiled False -- correct
for (a, b), c in [(("p", 1), 2)]:
    print(a, b, c)              # compiled p 1 2 -- correct (str slot at depth 2)
```

## Root pointers (measured by dumping the generated C / tracing the binder)

- The nested-target recursion in `_emit_target_assign` (emit_loops.py, inside
  `_gen_for_list`) and `_emit_slot_assign` (emit_infra.py, inside
  `_compr_list_loop`) hardcodes `boxed_slots=False` for the sub-slots
  (`_emit_target_assign(nested_ptr, nn, j, pair_elem, False)`), so a depth-2
  slot is read by the plain `mojo_list_get_int_fast_lenient` arm -- bare word,
  no kind marks -- and `a is None` compares that word with 0.
- The call sites that ENTER the recursion also pass `False` for the nested
  target slot itself (emit_loops ~4100: `_emit_target_assign(tuple_ptr, vn,
  slot_i, 'int64_t', False)`), so the outer flag (`_tuple_boxed_slots` /
  `_compr_boxed_slots`) never reaches the inner slots even when it is True --
  for `((0, 1), 2)` the heterogeneous kinds row drops the record and
  `_fl_no_slot_record` makes the flag True, and the recursion still binds bare.
- The zip shape works because the materialized zip sequence loses the
  `_tuple_slot_types` record (traced: `tst='<absent>' net='<absent>'`), so
  `_zip_bind_slot`'s `_nested_boxed` second clause fires and its recursion gets
  `boxed_slots=True` -- plus `_gen_for_zip` now passes `boxed_context=True`
  (the tuple-slot fix). The statement/comprehension LIST shapes keep their
  record and their recursion hardcodes False.
- The depth-2 str slot prints correctly through the typed read + `_actual_types`
  recovery; whatever routes the int slots, it must not regress that.

## Next step

Make the depth-2 recursion box non-str sub-slots the way the depth-1 arms do --
the inner tuple's kinds row is ALWAYS a runtime fact, so the recursion should
not depend on the outer list's record at all:

1. Pass the boxed decision through the nested-target recursion in
   `_emit_target_assign` / `_emit_slot_assign` (and the call sites that enter
   it) -- or, since the inner tuple's kinds row is always a runtime fact, box
   non-str sub-slots unconditionally there. Mirror what makes the zip arm work.
2. Keep str sub-slots on the get_str arm (the depth-2 str case above is the
   guard), and keep the sibling flat slots (`c` above) unchanged.
3. Quick test: the two repros above through `compile_mojo_to_gimple_exe`, exact
   stdout compare, plus the zip form and the str-slot form as guards. Add the
   cases to `test_tuple_slot_is_none_nested_regress.py` (the depth-1 file of
   this bug family).
