# GIR self-host worklist part 2 part 3: the tuple-slot spread arm of `lower_call_args`

Split from `GIR_selfhost_worklist-part2` (hard). `funcs/28` crashes the self-hosted compiler with
`object is not subscriptable`, and the one-pair path of `lower_call_args` is the named suspect.
Its spread arms are tuple-slots (this part), list/tuple-literal (part 2) and unknown-arity (part 1);
the `**` family is part 4. This part takes the tuple-slot arm,
`mojo/backend_gimple/emit_calls.py:13168-13175`, which turns a value with a per-slot type record
(a tuple literal, a tuple variable, or a call whose `-> tuple[...]` annotation is known) into one
pair per slot.

The other arms are separate parts and must not be touched here:
`GIR_selfhost_worklist-part2-part1.md` (unknown-arity `*x`, `emit_calls.py:13197`),
`GIR_selfhost_worklist-part2-part2.md` (list-literal spreads, `emit_calls.py:13184-13193`), and
`GIR_selfhost_worklist-part2-part4.md` (the `**dict` binder, `emit_calls.py:331`).

## Goal

Make `funcs/28`'s tuple-literal spread call compile and run under the self-hosted compiler with
CPython's stdout and exit code — `add3(*(1, 2), 3)` — together with the two neighbours of that
arm: a tuple VARIABLE spread (`t = (1, 2, 3); print(add3(*t))`) and a spread of a call returning a
tuple (`def pair(): return (1, 2)` / `print(add3(*pair(), 3))`).

## Measured (2026-12-10, this worktree)

- The reference path is correct and is the oracle: all three shapes are `SAME` under
  `python3 fire.py run` against `python3`, and `funcs/28` itself exits 0 with CPython's output.
- The arm resolves the value's arity and slot types from `gen._tuple_slot_types` (line 13168) or,
  failing that, from the callee's `-> tuple[...]` annotation via `_annotated_call_slots`
  (`emit_calls.py:13052`, called at 13170), then lowers each slot with `_tuple_elem_value`
  (line 13173).
- `_tuple_elem_value` (`mojo/middle/loops_shared.py:41`) is the one function that knows a
  call-returned tuple is an `int64_t` BOXED HANDLE and not a `MojoList *` (its own docstring says
  so). This arm is therefore the only place where a boxed tuple handle becomes element pairs, and
  the only arm whose emitted C can carry a `mojo_list_get_int` read of a boxed handle.
- There is no self-hosted binary in this worktree; building one is ~15 min / ~10 GB
  (`tools/selfhost_probe.py`), an integrator job for a light worker.
- The worklist measured the crash on mojoc43; this worktree cannot re-measure it, so which arm
  fails is still unconfirmed.

## Acceptance

- The three shapes above are OK under the self-hosted binary (probe verdict OK, exit 0, CPython's
  output), and `funcs/28` is OK once parts 1, 2 and 4 also cover their arms.
- The doc records which shape fails and, for a call-returned tuple, whether the value is read as
  the boxed handle `_tuple_elem_value` documents or as a plain list pointer — measured on the
  binary, not inferred.
- Reference behaviour is unchanged: the three shapes still print CPython's output under
  `fire.py run`.

## Done when

New test `test_gir_selfhost_worklist_part2_part3.py` (added by this part). It writes the three
shape programs into a scratch directory, asserts `python3 fire.py run` on each equals `python3` on
the same file, then runs `tools/selfhost_probe.py probe <SELFHOST_OUT> <prog1> <prog2> <prog3>`
and asserts every verdict is OK. It FAILS (does not skip) when `SELFHOST_OUT` is unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part3.py

The self-hosted half costs seconds per program; the one ~15-minute build behind `SELFHOST_OUT` is
the integrator's, exactly as for `test_selfhost.py`.

## Notes

- Measure before changing anything, and measure the three shapes separately: a tuple literal, a
  tuple variable and a call-returned tuple take different type evidence in the same arm
  (`_tuple_slot_types` keyed by value for the first two, the callee annotation for the third), so
  one failing and the others passing names the evidence that was lost.
- Do not add a second slot reader beside `_tuple_elem_value`; if the fix needs a typed read, reuse
  it (its two branches are the authority on `MojoList *` vs boxed handle).
- A LIST literal (`*[1, 2]`) is part 2's arm; the slots check runs first only when
  `_tuple_slot_types` has an entry, so check which arm the failing shape actually took before
  editing either.
