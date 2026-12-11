# Fresh string operand of `*` (repeat) is never freed

Part 1 of `bugs/hard/LAND-gate-native-dumpfull-part8.md` (see that doc's SPLIT line). Replaces the
deleted fresh `*` repeat-operand planning doc, whose work is carried here and in part 2.

## Goal

The string arms of `*` in `_lower_binary_tail` (`mojo/backend_gimple/emit_exprs.py`, the four
`gen._rt_into(t, 'mojo_cstr_repeat', ...)` calls, around lines 8968-9005) never free a fresh string operand.
`return s[0:1] * 3` lowers to `_t3 = mojo_cstr_slice_cp (s, ...)` then `_t4 = mojo_cstr_repeat (_t3, ...)` with no
`free (_t3)`. `mojo_cstr_repeat` copies its receiver into a new string and keeps nothing of it, so the operand is
dead once the repeat returns.

Port the string half of the archived branch change (commit `28788199b` on
`work/bug-gate-native-dumpfull-part8`, also `refs/archive/work/bug-gate-native-dumpfull-part8`): after each
`mojo_cstr_repeat` call, call `ginf.free_fresh_read_operand(gen, <operand node>, 'char *', <operand val>)` on the
operand that is the fresh one (`left_node`/`lv` for `s * n`, `right_node`/`rv` for the flipped `n * s`, and the
matching operand in the `char`-typed arms). Use the predicate as-is; do not add a new one.

Master does not have the branch's changes, so port by hand against master's text; do not merge the branch (the
branch also carries unrelated drift from an older master).

## Acceptance

- `return s[0:1] * 3` frees the slice temp exactly once, after `mojo_cstr_repeat`.
- `3 * s[1:3]` (flipped order) frees its slice temp exactly once, after the repeat.
- A named string operand (`t = s[0:1]; t * 3`) is not freed by the repeat.
- A 1000-iteration linked run of the string shapes prints the CPython answer (the runtime half of the branch's
  test, string cases only).

## Done when

Test: `test_repeat_frees_fresh_string_operand.py` (new; take the string cases from the branch's
`test_repeat_frees_fresh_operand.py`: `test_string_slice_repeat_frees_the_slice_after_the_repeat`,
`test_flipped_string_repeat_frees_the_slice_after_the_repeat`,
`test_named_string_operand_of_repeat_is_not_freed_by_the_repeat`,
`test_runtime_repeat_reads_are_unchanged_by_the_free` restricted to the string lines. Built on
`gimple_codegen.compile_to_gimple` plus `test_gimple.program_stdout_linked`, as `test_slice_frees_fresh_receiver.py`
is).
Command: `python3 test_repeat_frees_fresh_string_operand.py`
Red before the change on the string leak cases, green after.

Pins that must stay green: `test_truthiness_frees_fresh_temp.py`, `test_join_frees_fresh_operand.py`,
`test_slice_frees_fresh_receiver.py`.

Not owed here: the list arm (part 2), stdlib compile and the self-host build (the integrator's).
