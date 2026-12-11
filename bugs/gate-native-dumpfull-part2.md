# `min(<fresh>)` / `max(<fresh>)` leave their fresh list operand unfreed

Part 2 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc: a fresh
temporary consumed by a call that does not let it escape must be freed after the call.

## Goal

`min(...)` / `max(...)` over a fresh list operand (`max([3, 1, 2])`, `min(s.split(","))`) return an ELEMENT of the
operand. That element can alias storage the operand owns, so a plain free of the operand is unsafe (it would dangle the
result). Add the element-aliasing check first: free the operand only when the result cannot alias one of its elements
(for an int/float list the elements are values, so the free is safe; for a str/owned-strings list, the owned-strings
guard `_owned_str_elem_vals` already names the case where the free is unsafe, and must be respected). Wire the free into
the `min`/`max` lowering in `mojo/backend_gimple/emit_calls.py` through `ginf.free_fresh_read_operand`, the same helper
`sum`, `sorted` and `join` use.

Measure first with `compile_to_gimple` on `max([3, 1, 2])` and `min("a,b".split(","))` to see exactly which temp is
unfreed in each.

## Acceptance

- `max([3, 1, 2])` frees its display temp after the call; the returned value is unchanged.
- `min("b,a".split(","))` (owned-strings operand) is NOT freed by this change, and its result still prints `a`.
- A 1000-iteration linked run of a `max` over a fresh int list prints the expected total.

## Done when

Test (new): `test_minmax_frees_fresh_operand.py`, created next to `test_sorted_frees_fresh_operand.py` and modelled on it.
Command: `python3 test_minmax_frees_fresh_operand.py`
Red before the change on the int-list case, green after; the owned-strings case stays green both before and after.

Pins that must stay green: `test_sorted_frees_fresh_operand.py`, `test_sum_frees_fresh_operand.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).
