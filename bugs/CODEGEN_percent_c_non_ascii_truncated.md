# CODEGEN: the `%` operator's `%c` conversion truncates a non-ASCII code point to one byte

Found 2026-12-15 while landing the `chr()` non-ASCII fix (`mojo_chr` now
encodes the full code-point range through `mojo_cp_to_utf8`; this is the same
symptom class in the `%` operator's `c` conversion, which has its own
lowering and was not part of that fix).

## What was run

A program compiled with `test_gimple_runner.compile_mojo_to_gimple_exe`, its
stdout bytes compared with CPython on the same source:

| format | CPython | compiled |
|---|---|---|
| `"[%c]" % 233` | `[\xc3\xa9]` | `[\xe9]` |
| `"x=%c" % 233` | `x=\xc3\xa9` | `x=\xe9` |
| `"%5c" % 233` | `    \xc3\xa9` | `    \xe9` |
| `"%c-%c" % (72, 233)` | `H-\xc3\xa9` | `H-\xe9` |
| `ord("%c" % 233)` | `233` | `36864` |
| `"%c" % 0x1f600` | `\xf0\x9f\x98\x80` | `` (empty — the low byte is 0x00) |

`len("%c" % 233)` is 1 on both sides (the raw byte counts as one
"character"). The f-string path is NOT byte-truncated: `f"[{233:c}]"` gives
`[\xc3\xa9]` on both sides, because it routes through the runtime's
`mojo_fmt_int` 'c' branch, which encodes UTF-8.

Error cases also diverge: CPython raises `OverflowError: format argument: %c
argument not in range(0x110000)` for `"%c" % -1` and `TypeError: format
argument: %c requires an integer or a unicode character, not float` for
`"%c" % 233.5` (measured); the compiled path casts whatever word reaches it
and prints a raw low byte with exit 0.

## Root cause

`mojo/backend_gimple/emit_resolve.py`, `_format_percent_spec`, the
`conv == 'c'` arm — two lowering paths, both byte-level:

1. The BARE `%c` with an int operand emits
   `mojo_char_to_str((char)nv)` — the exact truncation the `chr()` builtin
   had until 2026-12-15 (the 256-entry table is indexed by the low byte).
2. Any `%c` spec that is not bare (`x=%c`, `%5c`, `%*c` — `full_spec != '%c'`)
   routes through C `sprintf` with a `%c` conversion, which writes ONE byte
   for an int operand.

A multi-spec format (`"%c-%c"`) lowers each spec through the same arm. The
runtime's own encoder (`mojo_fmt_int`'s 'c' branch, now sharing
`mojo_cp_to_utf8` in `runtime/fire_runtime.c`) is correct — the truncation is
entirely in the codegen fast paths.

## Expected

CPython parity: `"%c" % 233` is `'é'` (C3 A9) with `len` 1 and `ord` 233;
`"%c" % 0x1f600` is the 4-byte emoji; width forms pad by CODE POINT (CPython:
`"%5c" % 233` is 4 spaces + `é`); the two error cases raise with CPython's
own types and messages.

## Next step

1. Bare `%c` int path: lower to `mojo_chr` instead of `mojo_char_to_str` —
   it returns the code point's UTF-8 str for the whole range. Two follow-ons:
   the arm's comment already states the result must NOT be freed (the
   function stays absent from the codegen's `_FRESH_STRING_RETURNS`, same
   rule for `mojo_chr`), and `mojo_chr` raises `ValueError`/`TypeError` where
   CPython's `%c` raises `OverflowError`/`TypeError` — the messages differ
   (`chr() arg not in range(0x110000)` vs `format argument: %c argument not
   in range(0x110000)`) and OverflowError is NOT a ValueError subclass, so a
   `try/except ValueError` around CPython's form would not catch the runtime
   one; decide the arm's error contract explicitly.
2. Width/prefixed path: C `sprintf` `%c` cannot emit multi-byte UTF-8 or
   code-point-aware width, so it needs a runtime render+pad (the f-string
   engine's `_fmt_finish` already pads by code point — its 'c' branch now
   defaults to RIGHT align matching CPython; that separate alignment defect
   was fixed and pinned by `test_gimple_fstring_c_width_align.py`).
3. Quick test: the six shapes above (plus `"%c" % -1` / `"%c" % 233.5` error
   shapes) in a compiled program compared with CPython bytes — a new
   `test_percent_c*.py` sibling or an addition to
   `test_percent_c_static_width.py` (which pins only ASCII shapes today and
   would not notice).

## Not in scope

The f-string `{x:Nc}` ALIGNMENT divergence (left vs CPython's right) was a
separate defect on a separate path (runtime `mojo_fmt_int`, not the codegen
`%` fast paths), now fixed and pinned by `test_gimple_fstring_c_width_align.py`.