# GIR self-host worklist part 5 part 1: `"\xNN"` for NN >= 0x80 is a raw byte, not UTF-8 of U+00NN

Split from `bugs/hard/GIR_selfhost_worklist-part5.md` (hard). `_c_escape` in `mojo/middle/types.py`
passes `\xNN` through to C unchanged, so for NN >= 0x80 the C compiler stores the single raw byte NN.
CPython stores the code point U+00NN, which is two UTF-8 bytes. Today `"\xc0\x80"` (two code points,
U+00C0 and U+0080) becomes the bytes `C0 80`, which is exactly the modified-UTF-8 spelling of NUL that
part 5 uses. So this gap makes the NUL encoding non-injective and must be closed for part 5's encoding
to be sound.

## Goal

Encode each `\xNN` escape with NN >= 0x80 in a plain (non-bytes) string literal as the UTF-8 bytes of
U+00NN, in the one place the literal body is escaped (`_c_escape`, reached by `_lower_StringLiteral` and
by `gimple_codegen`'s `_emit_string_literal`). Leave `\xNN` for NN < 0x80 and the whole bytes-literal
path unchanged.

## Acceptance

- `len("\xe9")` is 1 and `print("\xe9")` prints the same bytes as CPython (`c3 a9`) under the reference
  codegen (`python3 fire.py build` then run), matching `python3 fire.py run`.
- `len("\xc0\x80")` is 2 and `"\xc0\x80" != "\x00"`, as in CPython.
- A bytes literal `b"\xc0\x80"` is unchanged (still the raw bytes `C0 80`).

## Done when

New test `test_gimple_string_escape_utf8.py` (added by this part). It holds a program with the
acceptance lines, runs it under `fire.py run` and the reference `fire.py build` path, and asserts the two
outputs equal CPython's bytes. Command: `python3 test_gimple_string_escape_utf8.py` (exit 0). It must
FAIL on the parent tree before the fix. Run it under `python3 tools/memslot.py --gb 8 --label
escape-utf8 -- python3 test_gimple_string_escape_utf8.py`.

## Notes

- Measure first on the parent tree: `print("\xe9")` piped through `xxd` should emit the single byte `e9`
  today (the raw-byte bug), where CPython emits `c3 a9`. `len` alone does not show the bug (it is 1 either
  way), so the byte dump is the measurement; record it in the test's docstring.
- Do not add a second escape decoder: `fire_compiler.decode_c_escapes` is the tree's one decoder, and
  `_c_escape`'s `\N{...}` arm already uses it. Route `\xNN` (NN >= 0x80) through the same mechanism or
  emit its UTF-8 octal escapes directly.
- Part 5's `_c_escape` NUL mapping (`C0 80`) must still run first, so an explicit `\x00` is unaffected.
