# Fresh list operand of `*` (repeat) is never freed

Part 2 of `bugs/hard/LAND-gate-native-dumpfull-part8.md` (see that doc's SPLIT line). Carries the list half of
the work of the deleted fresh `*` repeat-operand planning doc; part 1 carries the string half.

## Goal

The list arm of `*` in `_lower_binary_tail` (`mojo/backend_gimple/emit_exprs.py`, the
`mojo_list_repeat` call, around line 9011) never frees a fresh list operand. `len(xs[0:2] * 3)` lowers to
`_t3 = mojo_list_slice (xs, ...)` then `_t5 = mojo_list_repeat (_t3, ...)` with no `mojo_list_free (_t3)`. The
repeat copies the operand's ELEMENTS into a new list and keeps neither the operand shell nor its slot buffer, so
the operand temp is dead once the repeat returns. (The result `_t5` is already freed after the `len`.)

After the `mojo_list_repeat` call, free the fresh operand's own shell/slot buffer only, through the fresh-operand
predicate `emit_infra.is_fresh_container_operand` / the list free helper the other read-and-discard list consumers
use (on the archived branch this was `_free_fresh_container`; check the master helper of that name before
using it). Rules:

- The free releases the operand's shell and slot buffer (`mojo_list_free`), never its elements: the repeat result
  shares element pointers with the operand.
- A list operand that OWNS its element strings is never freed here. Follow the owned-strings guard the
  `sorted`/`sum` arms use: the owned-strings free must not be emitted for the operand.
- A named list operand (`t = xs[0:2]; t * 3`, or a parameter list) keeps its owner.

Port by hand against master's text; do not merge the archived branch `work/bug-gate-native-dumpfull-part8`
(commit `28788199b`), which carries unrelated drift from an older master.

## Acceptance

- `len(xs[0:2] * 3)` frees the slice temp after `mojo_list_repeat`, once, and never frees its elements.
- A named list operand of `*` is not freed by the repeat.
- An owned-strings list operand of `*` is never freed with its strings.
- A 1000-iteration linked run of the list shapes prints the CPython answer.

## Done when

Test: `test_repeat_frees_fresh_list_operand.py` (new; take the list cases from the branch's
`test_repeat_frees_fresh_operand.py`: `test_list_slice_repeat_frees_the_slice_after_the_repeat`,
`test_named_list_operand_of_repeat_is_not_freed_by_the_repeat`,
`test_owned_strings_list_operand_of_repeat_is_never_freed_with_its_strings`, and the list lines of
`test_runtime_repeat_reads_are_unchanged_by_the_free`. Built on `gimple_codegen.compile_to_gimple` plus
`test_gimple.program_stdout_linked`, as `test_slice_frees_fresh_receiver.py` is).
Command: `python3 test_repeat_frees_fresh_list_operand.py`
Red before the change on the list leak case, green after.

Pins that must stay green: `test_truthiness_frees_fresh_temp.py`, `test_join_frees_fresh_operand.py`,
`test_slice_frees_fresh_receiver.py`.

Not owed here: the string arms (part 1), stdlib compile and the self-host build (the integrator's).
