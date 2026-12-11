# Keyed `sorted(x, key=f)` leaves its fresh operand unfreed

Part 1 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc: a fresh
temporary consumed by a call that does not let it escape must be freed after the call.

## Goal

`sorted(<fresh list>, key=f)` lowers through `_lower_builtin_sorted_keyed` (`mojo/backend_gimple/emit_calls.py`) into
`mojo_sorted_by_keys`, which builds its own keys list and never frees the operand. The keyless form already does this
(`_lower_builtin_sorted` records `_src_at`/`_src_av` and calls `ginf.free_fresh_read_operand` for the list arms, commit
for Status 2026-12-10j). Give the keyed form the same treatment, with the same two guards: skip an operand whose
elements the list owns (`_owned_str_elem_vals`), and skip an operand that `_materialize_as_list` rebuilt.

Measure first with `compile_to_gimple` on `len(sorted([3, 1, 2], key=f))`-shaped snippets to confirm the display temp
is unfreed before changing anything.

## Acceptance

- `len(sorted([3, 1, 2], key=lambda v: -v))` (or a named `def` key) frees the display temp after the sort; the
  generated C has one `free` for it.
- A named operand, an owned-strings split operand, and a 1000-iteration linked run keep their current output.

## Done when

Test: `test_sorted_frees_fresh_operand.py` (add keyed cases next to the four existing ones).
Command: `python3 test_sorted_frees_fresh_operand.py`
Red before the change on the new keyed case, green after. The existing 4 cases stay green.

Pins that must stay green: `test_sum_frees_fresh_operand.py`, `test_call_arg_nonescaping_frees.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).
