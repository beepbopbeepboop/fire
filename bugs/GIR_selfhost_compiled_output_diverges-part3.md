# GIR_selfhost_compiled_output_diverges-part3: no `_KindRow` for a list whose slot kinds are all `i`

## Goal

The runtime keeps a 40-byte `_KindRow` (`runtime/fire_runtime.c:1630-1648`)
for every list that records its slot kinds. At the parent doc's 2026-12-08
`heap -s` reading the two open-addressing registries alone were ~7 GB of the
28.4 GB live set, and after the 2026-12-08 `_DictSlot` shrink the rows are the
next constant factor there. A list whose kinds are all `i` needs no row: every
reader already treats a missing row as "int fallback".

    mojo_list_get_kinds(l) == NULL
    mojo_list_slot_kind(l, i) == 'i'          (fire_runtime.c:1904-1916)
    mojo_repr_list_kinds(l, static_kinds)     walks the int accessor

So: a row exists only when (a) its `kinds` string holds a byte other than
`'i'`, or (b) `boxes != NULL` (the per-slot box cache), or (c) `repr_fn !=
NULL` (a registered struct's element repr). `mojo_list_set_kinds(l, "iiii")`
and `mojo_list_set_kinds_uniform(l, 'i')` must leave no row; `_list_word_push`
must not create one for an `i` append to a list with no row (its `prior` is
then `'i'`; an `i` append to a row that already says `'p'` still extends it);
`_kinds_set_byte` must create one when a typed store changes a slot to a
non-`i` kind (with no row, every preceding slot is `'i'` by this invariant,
which is exactly the `prior` value `_list_word_push` already uses);
`mojo_list_inherit_kinds` must still carry `repr_fn`, which is a row even when
the kinds are all `i`.

## Acceptance

- `_reg_kinds.used` does not grow for a program that only builds int lists;
  it does grow for a list with a `p`/`d`/`l`/`n`/`b`/`s` slot, for a list
  with a registered struct element repr, and for a list whose slot kind is
  changed after construction.
- The repr and slot reads of an all-int list are unchanged (still ints, still
  `0` printed as `0`, not `None`).
- `python3 test_ptr_registry.py` is green, including the ASan variant when
  clang is available; `test_runtime_diff.py` and `test_gimple.py` are green.
- Integrator measurement: the 10-minute footprint of
  `stage2/mojo --dump-full ../fire.py` falls, or stays inside the parent
  doc's noise band.

## Done when

`python3 test_ptr_registry.py --group kinds_table`

This group already owns `_reg_kinds`'s model. Add:
- an all-int case: `mojo_list_set_kinds(z, "ii")` leaves
  `mojo_list_get_kinds(z) == NULL`, `mojo_list_slot_kind(z, 0) == 'i'`, and
  `_reg_kinds.used` unchanged;
- a mixed case (e.g. `"ip"`/`"dp"`) that keeps a row and its bytes;
- a kind-changing store on an all-int list (`_kinds_set_byte`) that creates a
  row with all earlier slots `'i'` and the stored kind at the index;
- a `repr_fn` case (`mojo_list_set_elem_repr` on an all-int list) that keeps
  the row and its repr.

The first case FAILS on the unfixed tree: `test_ptr_registry.py:208` asserts
`mojo_list_get_kinds(z)` is `"ii"`; that assertion is the old behaviour and is
replaced by the four cases above.

## Notes

- Do not free or drop a row that carries `boxes` or `repr_fn`; the all-int
  test is on the kinds string only.
- In-place mutation must still be exact: `sort`/`reverse`/`del`/`insert`
  permute the kinds row with the slots (`_kinds_insert_byte` /
  `_kinds_remove_byte`). With no row, those operations only shift `'i'`s, and
  `_kinds_insert_byte`'s early `!r || !r->kinds` return is then correct; a
  non-int INSERT goes through `_list_word_push`, which already builds the row
  with `prior`.
- `mojo_list_set_kinds_uniform`'s stale comment (lines ~1889-1900) says
  `_kinds_forget` keeps the buffer alive forever; `_kinds_forget` does free
  `owned == 1` buffers today. Correct the prose while touching the call.
