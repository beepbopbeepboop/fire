# GIR_selfhost_compiled_output_diverges-part2: shrink the set slot to 24 B and the list header to 40 B

## Goal

Shrink the two most frequent container objects by their measured shape,
with NO semantic change (the parent doc's "shrink the objects" item, Status
2026-12-08c). It is a constant factor, not the reclamation answer, and the
parent doc says so; it is worth doing because the live set is ~253M mallocs
and these two headers are the largest populations.

1. `_SetSlot` (`runtime/fire_runtime.h:2199-2204`) is 32 B:
   `int tag; int64_t val_i; char *val_s; int64_t seq;`. `val_i` and `val_s`
   are mutually exclusive by `tag` (`-1` empty, `0` int, `1` str), so they
   are one 8-byte union: 4 + 4 pad + 8 + 8 = 24 B. Every `MojoSet` carries
   eight of them inline, so the set struct falls with it.
2. `MojoList` (`runtime/fire_runtime.h:743-748`) is 56 B with
   `MOJO_LIST_INLINE 4` (`:742`). `MOJO_LIST_INLINE 2` makes it 40 B, a
   48-byte malloc class (from 64). Three- and four-element lists then make
   one table allocation; that trade is the measurement the parent doc asked
   for. Its 2026-12-08c census put these two populations at 5.5 GB (85.2M
   lists in 64-byte blocks) and 2.0 GB (6.2M sets in 320-byte blocks); at
   these sizes the change is about 1.8 GB of the 28.4 GB live set (the list
   block 64 -> 48, the set 320 -> 256). That is arithmetic from that census,
   not a new measurement — the footprint run is the integrator's.

## Acceptance

- `sizeof(_SetSlot) == 24`, `sizeof(MojoList) == 40`, `MOJO_LIST_INLINE == 2`;
  `MojoSet` shrinks by the slot difference.
- Behaviour is unchanged: int and string set members, insertion order
  (`mojo_set_order_indices`), growth past the inline table, list growth past
  the inline buffer, `mojo_list_init`/`destroy` on stack storage, tuple
  marking, kinds inheritance, and the existing `_PtrReg`/`_reg_kinds` tests.
- `python3 test_ptr_registry.py` is green (it includes `fire_runtime.c` and
  runs the harness at `-O0`/`-O2`, with ASan when clang is present).
- `test_runtime_diff.py` (compiled vs interpreted) stays identical over its
  corpus; `test_gimple.py` is green.
- Integrator measurement: the 10-minute footprint of
  `stage2/mojo --dump-full ../fire.py` falls, or stays inside the run-to-run
  noise band recorded in the parent doc. Neither number is this part's test.

## Done when

`python3 test_ptr_registry.py`

Add to the harness:
- a compile-time `_Static_assert(sizeof(_SetSlot) == 24, "set slot is 24 B")`
  and `_Static_assert(sizeof(MojoList) == 40, "list header is 40 B")` (or
  `assert(...)` on `sizeof`, which the harness's assert tripwire already
  proves live);
- a set round-trip crossing the inline/growth boundary with BOTH an int and a
  string member, checking membership and insertion order, so a union written
  through the wrong `tag` cannot pass.

Both size asserts are red on the unfixed tree (32 and 56). Update the stale
sizes in the file's own prose: the docstring's "MojoList's 4-slot inline
buffer" (line 13-18) and the `sizeof(MojoList) is 56` note at line 160.

## Notes

- The union is read only through `tag`; no code may touch `val_i` for a
  string slot or `val_s` for an int slot. `seq` stays a real field — it is
  the insertion-order key.
- `MojoList`'s invariant comment (`data == inl` only while inline; never
  copied by value) is unchanged by the size. `test_list_inline` uses
  `MOJO_LIST_INLINE` symbolically, so it should keep working.
- `test_ptr_registry.py:160`'s "malloc hands out 64-byte blocks and
  sizeof(MojoList) is 56" is the explanation of the old hash collision; after
  this change the list is 40 B and the block 48. The hash (`_kinds_home`) is
  still required — do not weaken the collision test, only correct its prose.
