# GIR self-host worklist part 6 part 1: annotate `gen` in `_lower_StringLiteral`

Split from `GIR_selfhost_worklist-part6` (hard). Parent context: on the self-hosted binary, the `!a` /
`!r` conversion of a literal f-string is dropped, because the `(kind, text, _spec, _conv)` tuples
from `gen._parse_fstring_parts(val)` are read as boxed words.

## Goal

Give the `gen` parameter of `mojo/backend_gimple/emit_exprs.py::_lower_StringLiteral` a type
annotation, so the call `gen._parse_fstring_parts(val)` has a receiver type on the self-hosted path
and the row-annotation hook (`gimple_codegen.py::GimpleGen._lower_call`, which types loop slots from
`-> list[tuple[...]]` returns) can fire there.

## Acceptance

- `_lower_StringLiteral`'s first parameter is annotated with the generator class (the same class
  the other `_lower_*` helpers in this file use, if any; otherwise the one `gimple_codegen.py`
  defines for `_parse_fstring_parts`).
- The reference path is unchanged: `fire.py --dump-full` of `tools/pydiff_corpus/strings/10_fstring_conversions.py`
  still emits exactly 2 `mojo_ascii_escape (` calls, and `fire.py run` output is unchanged.
- The self-hosted probe (integrator's job, not part of this part's quick test) reads `identical`,
  or, if it still reads `DIFFERENT`, the fallback is `GIR_selfhost_worklist-part6-part2.md`.

## Done when

`python3 test_gir_selfhost_worklist_part6_part1.py` exits 0 (prints `PASS: gen is annotated as ...`).
The test is `test_gir_selfhost_worklist_part6_part1.py`, a structural AST guard that runs in
milliseconds and fails on the unannotated `gen` today.

## Notes

- Do not re-annotate a local (`parts: list[...] = ...`). That was tried and reverted: a local's
  annotation does not type the loop slots (`gen._tuple_slot_types` is per variable).
- An annotation that names a class must not create an import cycle between `emit_exprs.py` and
  `gimple_codegen.py`; use a string annotation or a `TYPE_CHECKING` import if the class lives in
  `gimple_codegen.py`, and check that the self-host compile still imports the module.
- Blast radius is small (one signature), but the stdlib compile's `skip` and `U` counts must not
  rise. That run is the integrator's gate, not this part's quick test.
