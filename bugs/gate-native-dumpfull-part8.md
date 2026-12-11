# Fresh operand of `*` (repeat) is never freed

Part 8 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc: a fresh
temporary consumed by a call that does not let it escape must be freed after the call. Parts 1-7 of the original
split have landed and been deleted; this is the next measured consumer class.

## Goal

Measured with `compile_to_gimple` on the current tree: `return s[0:1] * 3` lowers to
`_t3 = mojo_cstr_slice_cp (s, ...)` then `_t4 = mojo_cstr_repeat (_t3, ...)` with no `free (_t3)` anywhere in the
body, and `len(xs[0:2] * 3)` lowers to `_t3 = mojo_list_slice (xs, ...)` then
`_t5 = mojo_list_repeat (_t3, ...)` with no `mojo_list_free (_t3)`. Both runtimes copy their operand into a new
result and retain nothing of it, so the operand temp is dead once the repeat returns.

The repeat arms are in `_lower_BinaryOp` in `mojo/backend_gimple/emit_exprs.py` (the `mojo_cstr_repeat` calls and
the `mojo_list_repeat` call). Free the fresh operand after the repeat through
`emit_infra.free_fresh_read_operand`, the predicate every other read-and-discard consumer uses, so a named operand
(`t = s[0:1]; t * 3`, or a parameter list) keeps its owner. For the list arm the free must release only the
operand's own shell/slot buffer (`mojo_list_free`), never its elements: the repeat result shares element pointers
with the operand. Follow the owned-strings guard the `sorted`/`sum` arms use if the operand node is one the
lowering registered as owning its strings.

Measure first with `compile_to_gimple` on the two snippets above to confirm both temps are unfreed before
changing anything.

## Acceptance

- `return s[0:1] * 3` frees the slice temp after `mojo_cstr_repeat`; `len(xs[0:2] * 3)` frees the slice temp
  after `mojo_list_repeat` (the repeat result `_t5` is already freed after the `len`).
- A named/borrowed operand of `*` is not freed.
- A 1000-iteration linked run of both shapes prints the CPython answers.

## Done when

Test: `test_repeat_frees_fresh_operand.py` (new; shape assertions via `compile_to_gimple` plus a linked
1000-iteration runtime check, following `test_slice_frees_fresh_receiver.py`).
Command: `python3 test_repeat_frees_fresh_operand.py`
Red before the change on the two leak cases, green after.

Pins that must stay green: `test_truthiness_frees_fresh_temp.py`, `test_join_frees_fresh_operand.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).
