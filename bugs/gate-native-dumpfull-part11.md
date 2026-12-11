# Subscript of a fresh call result (`make()[0]`) leaves the call result unfreed

Part 11 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc: a fresh
temporary consumed by a call that does not let it escape must be freed after the call.

## Goal

Measured with `compile_to_gimple` on the current tree: with `make() -> list[int]` returning `[1, 2, 3]`,
`return make()[0]` lowers to `_t1 = make ()`, `_t3 = mojo_list_get_int_checked (_t1, _t2)`, `return _t3` — `_t1`
is never freed. Sibling shapes already behave: `len(make())` frees the call result after the `len`, and the
landed part 4 freed a slice OF a call result (`make()[1:3][0]`, `test_subscript_of_slice_frees_fresh_receiver.py`
— note that file's call-result case is the slice shape, not this direct-subscript shape).

The list arm of `emit_calls._lower_subscript` registers a slice temp as fresh and frees it after the read
(part 4). Extend the same treatment to a container operand that is a call result (a fresh temp the lowering
itself produced), freeing its shell after `_ls_list` has read the element. `mojo_list_free` releases only the
shell's slot buffer; the element read out is a word copied from a slot (an int, or a `char *` the list owns), so
the read stays valid — the same argument part 4's commit makes for the slice temp. A named container
(`xs[0]`) keeps its owner, and a container the caller still needs is never in this shape. Measure the
`str`-element and boxed arms too and follow the guards part 4 used there; do not free elements.

Measure first with `compile_to_gimple` on `make()[0]`, `make_str()[0]` (a `list[str]` maker) and `xs[0]`
before changing anything.

## Acceptance

- `make()[0]` frees the call-result temp after `mojo_list_get_int_checked`; a `list[str]` maker's element is
  returned intact with only the shell freed.
- A named list subscript (`xs[0]`) is not freed.
- A 1000-iteration linked run calling the maker and subscripting prints the CPython sum.

## Done when

Test: `test_subscript_of_call_result_frees_fresh_receiver.py` (new; shape assertions via `compile_to_gimple`
plus a linked 1000-iteration runtime check, following `test_subscript_of_slice_frees_fresh_receiver.py`).
Command: `python3 test_subscript_of_call_result_frees_fresh_receiver.py`
Red before the change on the leak cases, green after.

Pins that must stay green: `test_subscript_of_slice_frees_fresh_receiver.py`,
`test_subscript_frees_fresh_string_receiver.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).
