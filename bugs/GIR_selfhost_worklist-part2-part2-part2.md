# GIR self-host worklist part 2 part 2 part 2: the `add3(*[...])` list-literal spread shapes, binary verdict

Split from `GIR_selfhost_worklist-part2-part2` (hard). This part covers the two call shapes where a
list literal is spread into a user function with three parameters:

    add3(*[1], *[2, 3])          two literal spreads in one call (3 pairs, 2 source arguments)
    add3(*[n, n + 1, n + 2])     elements taken from variables (3 pairs, 1 source argument)

## Goal

Pin the reference lowering of both shapes, and get the self-hosted binary's verdict on them, so the
next round knows whether the list-literal arm (`emit_calls.py:13184-13200`) is a crash site at all.

## Acceptance

- Both shapes dump (`fire.py --dump-full`) to a call of `add3` with three arguments, and the reference
  run matches CPython (`321`, `654`).
- The doc's Status records the binary's `selfhost_probe` verdict for each shape, measured on a built
  `mojo_selfhost`. If both are `identical`, this part closes as "not the crash site" for these shapes.

## Done when

Test `test_gir_selfhost_worklist_part2_part2_part2.py` (added by this part, in the tree). It dumps
both shapes with `fire.py --dump-full` (about a second, no binary) and asserts each dump has an
`add3_<hash>(...)` CALL (after `=`, not the prototype) with three arguments.

    python3 test_gir_selfhost_worklist_part2_part2_part2.py

It passes now.

## Status (2026-12-12): reference pin landed; binary verdict still the integrator's

Landed: the test above. Measured on the reference dump:

- `add3(*[1], *[2, 3])` dump: `_t8 = add3_37bd8e (_t9, _t10, _t11);`, a three-argument call on the
  three element temporaries. Correct.
- `add3(*[n, n + 1, n + 2])` dump: `_t11 = add3_37bd8e (n, _t12, _t13);`, a three-argument call, with
  the non-literal elements unboxed through `mojo_unbox_plain` first. Correct.

Not measured: the self-hosted binary's dumps for these shapes. This worktree has no `mojo_selfhost`,
and a build is an integrator job (`python3 tools/selfhost_probe.py build <dir>`, about 15 minutes,
about 10 GB). The integrator runs:

    python3 tools/selfhost_probe.py probe <dir> <shape1.mojo> <shape2.mojo>

and records here, per shape, `identical` or `DIFFERENT`. The shape files are the two `SHAPES` entries
in `test_gir_selfhost_worklist_part2_part2_part2.py`. Note `probe` compares the binary's `--dump-full`
with `fire.py --dump-full`; it does not run the program.

Decision rule for the next round, from that verdict:

- Both `identical`: this arm is not the crash site for these shapes. Close this part, and look at the
  other parts of `GIR_selfhost_worklist-part2-part2`'s split.
- `add3(*[1], *[2, 3])` DIFFERENT only: the multi-spread count (3 pairs, 2 arguments). Look at the
  `len(arg_pairs) == _nargs` guard in `_expand_sole_spread_into_fixed_slots` (`emit_calls.py:13292`)
  and the ordinary positional binding in `_lower_named_call`.
- `add3(*[n, n + 1, n + 2])` DIFFERENT only: the per-element expansion (`emit_calls.py:13193-13200`)
  for a non-literal element.

Related: `print(*[1, 2, 3])` used to be wrong on the REFERENCE dump (it lowered
to a list repr, printing `[1, 2, 3]`); fixed by splicing literal spreads in
`_gen_print` (`_splice_known_arity_spreads`, `mojo/backend_gimple/emit_infra.py`,
commit 51a2237de), and that part's bug doc was deleted with the fix. That shape
is not in this part.
