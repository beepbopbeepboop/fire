# Subscript of a slice (`s[1:4][0]`) leaves the slice temp unfreed

Part 4 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc: a fresh
temporary consumed by an expression that does not let it escape must be freed after that expression.

## Goal

A single subscript applied to a slice (`s[1:4][0]`, `f(x)[1:3][0]`) lowers to a fresh slice value that is read once and
then dropped. The fresh-receiver case of a slice is already handled (Status 2026-12-10c in the hard doc); the
subscript-of-slice form is not. In the subscript lowering in `mojo/backend_gimple/emit_calls.py` (or the character
subscript path that the fresh-receiver-of-a-character-subscript work touched), register the slice result as a fresh
read operand and free it after the element is read. The element read must be copied out BEFORE the free if it aliases
the slice's storage; check the element type first (a str element of a sliced list is owned by the list and must not be
freed).

Measure first with `compile_to_gimple` on `print(s[1:4][0])` for a list of ints and for a list of strings.

## Acceptance

- `print([1, 2, 3, 4][1:3][0])` frees the slice temp once, after the read; output is `2`.
- For a list of strings, the element is not freed (it is owned by the list), and the output is unchanged.
- A 1000-iteration linked run prints the expected sum.

## Done when

Test (new): `test_subscript_of_slice_frees_fresh_receiver.py` in the repo root.
Command: `python3 test_subscript_of_slice_frees_fresh_receiver.py`
Red before the change on the int-list case, green after; the string-list case is green both before and after.

Pins that must stay green: `test_print_frees_fresh_temp.py`, `test_call_arg_nonescaping_frees.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).
