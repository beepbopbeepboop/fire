# GIR self-host worklist part 2 part 2: the list-literal spread arm of `lower_call_args`

Split from `GIR_selfhost_worklist-part2` (hard). `funcs/28` crashes the self-hosted compiler with
`object is not subscriptable`, and the one-pair path of `lower_call_args` is the named suspect.
Its spread arms are tuple-slots (part 3), list/tuple-literal (this part) and unknown-arity (part 1);
the `**` family is part 4. This part takes the list-LITERAL spread arm,
`mojo/backend_gimple/emit_calls.py:13184-13193`, which expands `f(*[1, 2])` into one pair per
element.

The other arms are separate parts and must not be touched here:
`GIR_selfhost_worklist-part2-part1.md` (unknown-arity `*x`, `emit_calls.py:13197`),
`GIR_selfhost_worklist-part2-part3.md` (tuple-slot spreads, `emit_calls.py:13168-13175`), and
`GIR_selfhost_worklist-part2-part4.md` (the `**dict` binder, `emit_calls.py:331`).

## Goal

Make `funcs/28`'s list-literal spread calls compile and run under the self-hosted compiler with
CPython's stdout and exit code: `add3(*[1], *[2, 3])` (two literal spreads in one call),
`add3(*[n, n + 1, n + 2])` (elements from variables), and `print(*[1, 2, 3])`.

## Measured (2026-12-10, this worktree)

- The reference path is correct and is the oracle: all three shapes are `SAME` under
  `python3 fire.py run` against `python3`, and `funcs/28` itself exits 0 with CPython's output.
- The arm lowers each literal element into its own pair (`emit_calls.py:13188-13192`), so
  `arg_pairs` has one entry per ELEMENT, not one per source argument
  (`add3(*[1], *[2, 3])` is 3 pairs for 2 source arguments).
- The value-consuming consumer `_expand_sole_spread_into_fixed_slots` only packs and expands when
  `len(arg_pairs) == len(node.args)` (`emit_calls.py:13283`). That is FALSE for these shapes, so
  the packing is skipped and the expanded pairs go to `_lower_named_call`'s ordinary
  positional binding. The one-pair packing is therefore not what these calls exercise — if one of
  them fails on the binary, the cause is what the ordinary path does with an element pair.
- There is no self-hosted binary in this worktree; building one is ~15 min / ~10 GB
  (`tools/selfhost_probe.py`), an integrator job for a light worker.
- The worklist measured the crash on mojoc43; this worktree cannot re-measure it, so which arm
  fails is still unconfirmed.

## Acceptance

- The three shapes above are OK under the self-hosted binary (probe verdict OK, exit 0, CPython's
  output), and `funcs/28` is OK once parts 1, 3 and 4 also cover their arms.
- The doc records which of the three places the failure is in — the per-element expansion, the
  `len(arg_pairs) == _nargs` guard that skips the packing, or the ordinary positional binding —
  measured on the binary, not inferred.
- Reference behaviour is unchanged: the three shapes still print CPython's output under
  `fire.py run`.

## Done when

New test `test_gir_selfhost_worklist_part2_part2.py` (added by this part). It writes the three
shape programs into a scratch directory, asserts `python3 fire.py run` on each equals `python3` on
the same file, then runs `tools/selfhost_probe.py probe <SELFHOST_OUT> <prog1> <prog2> <prog3>`
and asserts every verdict is OK. It FAILS (does not skip) when `SELFHOST_OUT` is unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part2.py

The self-hosted half costs seconds per program; the one ~15-minute build behind `SELFHOST_OUT` is
the integrator's, exactly as for `test_selfhost.py`.

## Notes

- Measure before changing anything: run the three shapes on the binary and record which one fails.
  If none fails, this arm is not the crash site — say so here and close the part; do not invent a
  fix for it.
- If only `add3(*[1], *[2, 3])` fails while a single literal spread passes, the cause is the
  multi-spread count (more pairs than source arguments), not the per-element lowering.
- A tuple literal (`*(1, 2)`) is part 3's arm when `_tuple_slot_types` has it (the slots check at
  `emit_calls.py:13168` runs first); do not move that shape here.
