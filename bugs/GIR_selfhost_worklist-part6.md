# GIR self-host worklist part 6: `!a` conversion dropped on a literal f-string

Split from `GIR_selfhost_worklist` (hard). In a literal f-string, the `!a` conversion is dropped
in the compiled path, so the value is formatted with `str` where CPython uses `ascii()`.

Affected corpus program: `strings/10_fstring_conversions.py`.

## Goal

Make the compiled f-string lowering honour the `!r`, `!s` and `!a` conversions on a literal f-string
(as it already does on a non-literal one, if it does; measure that first).

## Acceptance

- `strings/10_fstring_conversions.py` is OK under the self-hosted binary.
- `f"{x!a}"` for a non-ASCII string prints the `ascii()` escaping, matching CPython.
- The doc states whether the non-literal f-string path already handles `!a`; if it does, the fix
  reuses that path and does not add a parallel one.

## Done when

New test `test_gir_selfhost_worklist_part6.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/strings/10_fstring_conversions.py`
and asserts verdict OK. It fails when `SELFHOST_OUT` is unset.

## Notes

- Find where the f-string parser stores the conversion character and where the literal-chunk
  path reads it. The drop is at the handoff between them.
