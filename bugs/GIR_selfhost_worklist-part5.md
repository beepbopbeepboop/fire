# GIR self-host worklist part 5: `repr("\x00")` prints `''`

Split from `GIR_selfhost_worklist` (hard). A `'\x00'` string literal compiles to an empty C string,
so `repr("\x00")` prints `''` where CPython prints `'\x00'`.

Affected corpus program: `strings/18_repr_string_quotes.py`.

## Goal

Make the self-hosted compiler lower a string literal containing an embedded NUL to a C string
with the correct length (or an escaped byte sequence), so `repr` sees the NUL and prints `'\x00'`.

## Acceptance

- `strings/18_repr_string_quotes.py` is OK under the self-hosted binary.
- `print(repr("\x00"))` prints `'\x00'`, and `len("\x00")` is 1.
- The doc records where the literal is emitted as a NUL-terminated C string and where its length
  is lost.

## Done when

New test `test_gir_selfhost_worklist_part5.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/strings/18_repr_string_quotes.py`
and asserts verdict OK. It fails when `SELFHOST_OUT` is unset.

## Notes

- Measure the reference path first (`python3 fire.py run` on a two-line program). If the reference
  is already right, the defect is only in the compiled literal emitter; say so in the doc.
- A NUL inside a literal cannot be represented as a plain C string; the fix is to carry the length
  (the runtime string constructor that takes a length) rather than to strip the NUL.
