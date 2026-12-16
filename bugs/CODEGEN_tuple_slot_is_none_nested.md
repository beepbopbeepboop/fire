# `a is None` on a nested tuple slot answers True for the integer 0

Found 2026-12-15 while fixing the zip target-bind defects. The top-level zip
slot form is fixed there; the same symptom one nesting level down is NOT --
in plain tuple-list loops as well as nested-target zip comprehensions. All
repros via `compile_mojo_to_gimple_exe`,
`python3 tools/memslot.py --gb 8 --label <x> -- python3 <mini>`.

```python
print([a is None for a, b in [(0, 10), (7, 20)]])            # compiled [True, False], want [False, False]
print([(a is None, c is None) for (a, b), c
       in zip([(0, 1), (2, 3)], [10, 20])])                  # compiled [(True, False), (False, False)], want all False
for a, b in [(0, 10), (7, 20)]:
    print(a is None)                                          # compiled True False, want False False
```

## Root pointers

- A list of tuples records no compile-time per-slot types on the OUTER list
  (probed: literal and variable forms alike carry neither
  `_tuple_slot_types[outer]` nor `_nested_elem_types[outer]`), so every loop
  path falls back to the int64_t/no-evidence bind for the inner slots. The
  inner tuples carry runtime kinds rows ("ii"/"pp"/"in"), which nothing here
  consults at bind time.
- `_compr_list_loop`'s boxed arm (emit_infra ~11830) and `_gen_for_list`'s
  `_emit_target_assign` boxed arm (emit_loops ~3986) read the slot with
  `mojo_list_get_boxed` and mark boxed (+ boxed_container) but NOT
  maybe-none, and read it untagged -- so `_lbt_boxed_none_compare`'s
  kind-read arm (needs tagged/maybe-none) declines and the proven-int fold
  has no evidence; the compare falls to the bare-word compare against 0.
  Marking maybe-none alone was probed on the zip nested arm and did NOT
  change the answer -- the gate also needs the tagged read (compare the
  single-target kinds arm, emit_infra ~11941, which reads
  `mojo_list_get_boxed_tagged` + marks maybe-none).
- The zip nested arm (`_zip_bind_slot` in emit_loops) mirrors the plain
  boxed bind for comprehensions, so it inherits this exactly.

## Next step

Bind unknown-kind tuple slots the way the single-target kinds arm does --
`mojo_list_get_boxed_tagged` + `_word_mark_maybe_none` -- in the ONE shared
slot-assign rule both `_gen_for_list` and `_compr_list_loop` (and
`_zip_bind_slot`'s nested arm) use, then re-probe the three repros above
plus str/None/bool inner slots (`[(0, None)]`, `[('p', 1)]`) for regressions
in append/repr routing. Quick test: the repros via
`compile_mojo_to_gimple_exe`, exact stdout compare.
