# Keyed `min`/`max` leaves its operand and the `mojo_sorted_by_keys` keys list unfreed

Part 9 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc: a fresh
temporary consumed by a call that does not let it escape must be freed after the call.

## Goal

Two measured leaks share the `mojo_sorted_by_keys(items, keys, reverse)` runtime call
(`runtime/fire_runtime.c`: it returns `mojo_list_copy(items)` permuted by `keys` and retains neither argument):

1. `max([3, 1, 2], key=k)` (named `def k`) lowers to a display list `_t1` and a keys list `_t10`, then
   `mojo_sorted_by_keys (_t1, _t10, 1)` with no free of either. The keyless arms were freed by the landed part 2
   (`test_minmax_frees_fresh_operand.py`); the keyed arms in `emit_calls._lnc_minmax` were not.
2. `len(sorted([3, 1, 2], key=k))` already frees the display operand (landed part 1) but not the keys list the
   lowering built for `mojo_sorted_by_keys` (`emit_calls._lower_builtin_sorted_keyed`).

Free the keys list after the `mojo_sorted_by_keys` call at both sites (its shell at minimum; measure whether the
keys elements are owned by the keys list before choosing shell-only vs owned-strings free — the sort result
contains the items' elements, never the keys, so no key storage escapes into the result). For keyed min/max also
free the fresh operand with the plain arms' guards from `test_minmax_frees_fresh_operand.py`: a pointer-element
list (the winner aliases an element) and an owned-strings list keep their operand. The sorted-keyed site needs
no operand change (part 1 landed it) — do not free it twice.

Measure first with `compile_to_gimple` on both snippets above to confirm the unfreed temps before changing
anything.

## Acceptance

- `max([3, 1, 2], key=k)` frees the display temp and the keys list after the sort/scan; the result is unchanged.
- `len(sorted([3, 1, 2], key=k))` frees the keys list (display temp still freed exactly once).
- A named operand and an owned-strings operand of keyed `min`/`max` keep their current (unfreed) behaviour.
- A 1000-iteration linked run of keyed `max` prints the CPython answer.

## Done when

Test: `test_minmax_frees_fresh_operand.py` (add keyed cases next to the five existing ones, including a
keys-list-free assertion for the keyed `max` shape).
Command: `python3 test_minmax_frees_fresh_operand.py`
Red before the change on the new keyed cases, green after. The existing 5 cases stay green.

Pins that must stay green: `test_sorted_frees_fresh_operand.py` (its keyed cases gain the keys-list assertion
only if the fixer puts the sorted-side case there instead — either way exactly one home for it).

Not owed here: stdlib compile and the self-host build (the integrator's).
