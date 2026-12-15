# CODEGEN: `chr(n)` for n >= 0x80 returns one truncated byte, not the UTF-8 character

Found 2026-12-11 while writing the non-printable `repr` regression test
(`test_gimple_string_nul_literal.py`, `PRINTABLE_PROGRAM`).

## What was run

A compiled program (`python3 fire.py build -o <exe> <src>`, then run) that prints
`repr(chr(cp))` for several code points, compared with CPython:

| `chr(cp)` | CPython `repr` | compiled binary |
|---|---|---|
| `chr(0xe9)` | `'é'` (UTF-8 `C3 A9`) | a single raw byte `E9` |
| `chr(0x3000)` | `'　'` | `''` (empty) |
| `chr(0x2028)` | `' '` | `'('` |
| `chr(0x10ffff)` | `'\U0010ffff'` | one raw byte `FF` |

Re-verified on current master (2026-12-14, during the part5 rescue rebase):
`mojo_chr` still ends with `return mojo_char_to_str((char)code);`. A compiled
program printing `repr(chr(0xe9))` and `repr(chr(0x3000))` gives a raw single
byte `E9` inside the quotes and `''` where CPython gives `'é'` and
`'\u3000'`; `len(chr(0xe9))` is 1 on both (the raw byte counts as one
character).

## Root cause

`runtime/fire_runtime.c` `mojo_chr` ends with
`return mojo_char_to_str((char)code);`. `mojo_char_to_str(char c)` builds a one-byte
str from `_mojo_char_tbl`, so every code point above 0x7F is truncated to its low byte.
Only 0x01..0x7F is right; 0x80..0xFF is a raw byte instead of its UTF-8 encoding;
anything above 0xFF is garbage. (The NUL case is already handled: `chr(0)` returns
`_mojo_nul_char`, the `C0 80` pair.)

## Expected

`chr(n)` returns the str whose UTF-8 is the code point's encoding, so `len(chr(n))` is 1
for every valid n, and `repr`/`print`/`ord` agree with CPython. `chr(0)` already does this.

## Next step

In `mojo_chr`, for `code >= 0x80` build the UTF-8 bytes of the code point (1-4 bytes,
the same encoder `mojo_codepoint_escape`'s neighbours use) and register the result with
`mojo_str_register` (or the existing non-ASCII str constructor), instead of calling
`mojo_char_to_str((char)code)`. Keep the ASCII table path unchanged. Quick test: add
`chr(0xe9)`, `chr(0x3000)`, `chr(0x10ffff)` to a compiled program in
`test_gimple_string_nul_literal.py` (or a sibling `test_gimple*.py` for `chr`), compared
with CPython bytes; it fails on the current runtime and passes after. Surrogates
(U+D800..U+DFFF) cannot be a valid UTF-8 str and need a stated choice (CPython keeps
them; the runtime cannot), so the test should not include them.

## Not in scope of the repr fix

The repr fix (`mojo_repr_str` + `runtime/fire_repr_printable.inc`) is verified with
`\U` string-literal escapes, not `chr()`, precisely because of this defect.
