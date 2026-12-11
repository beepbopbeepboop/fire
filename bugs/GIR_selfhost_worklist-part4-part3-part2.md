# GIR self-host worklist part4-part3, part 2: pin the reference slot-kind strings for None/bool/nested literals

Split from `GIR_selfhost_worklist-part4-part3` (hard).

## Goal

The reference (Python) compiler's list-literal kind strings are measured correct
(2026-12-10): `[1, "two", None, True]` yields `ipnb`, and the inner `[None]` of
`{"outer": {"inner": [None]}}` yields `n`. Nothing in the fast tier pins that. Add a coverage
test so a regression in the reference lowering of `None` or bool slots fails cheaply, before
anyone needs a 15-minute self-host build to see it.

The test pins the output of `_literal_slot_kinds` (`mojo/backend_gimple/emit_exprs.py` ~12552)
for the literal shapes below, through the reference `compile_to_gimple` path. It does not
touch the self-hosted compiler; that is part 3.

## Acceptance

- The test passes on the current tree. This part is coverage, not a behaviour change, so a
  red result here is a finding to file, not a reason to change the lowering in this part.
- For each shape the emitted kinds string is asserted exactly, and asserted to contain no
  `i` where the slot is `None` or a bool:
  - `[1, "two", None, True]` -> `ipnb`
  - `[None]` (inner of `{"outer": {"inner": [None]}}`) -> `n`
  - `[True, False]` -> `bb`
  - `[1, 2]` -> `ii` (control: homogeneous ints keep their byte, and the row is not forced)
- The `mojo_list_set_kinds` call for the mixed literal is checked for the same string.

## Done when

New test `test_gir_selfhost_worklist_part4_part3_part2.py` (added by this part). It lowers
each shape with the reference `compile_to_gimple`, reads the kinds string the lowering
records, and asserts the four strings above. Run:

    python3 test_gir_selfhost_worklist_part4_part3_part2.py

Exit 0 is the pass. It needs no self-host build and no `SELFHOST_OUT`. It must run in the
fast tier, so keep each lowering to the one literal, not a full module.

## Notes

- If the reference lowering does NOT yield `ipnb` or `n` on the current tree, do not fix it
  here. File the mismatch as its own bug doc under `bugs/` with the exact `set_kinds` string
  observed, and mark this part's test `expect=` with a reason and that doc link only if the
  test is registered (it is not, by default).
- Read `test_ptr_registry.py --group kinds_table`, `test_mixed_kind_name_representation.py`
  and `test_rowless_list_repr.py` before writing the test. They pin the runtime table and the
  rowless-list behaviour this part must not contradict.
- Independent of part 1; can land in either order.
