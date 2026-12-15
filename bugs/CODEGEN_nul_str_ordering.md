# Compiled str ordering is wrong for a str holding a NUL (C0 80)

Found 2026-12-11 while fixing `list(s)` / comprehension iteration over NUL-bearing strings
(`GIR_selfhost_worklist-part5`).

## What was run

`print(repr(sorted(u)))` with `u = "é\x00x"`, built by `fire.py build` (reference codegen),
compared to CPython bytes.

- CPython: `['\x00', 'x', 'é']`
- Compiled binary: `['x', '\x00', 'é']`

Re-verified on current master (2026-12-14, during the part5 rescue rebase): a program
printing `repr(sorted(u))` with `u = "é\x00x"` and `"\x00" < "x"`, built by
`fire.py build`, prints `['x', '\x00', 'é']` and `False` where CPython prints
`['\x00', 'x', 'é']` and `True`. `test_gimple_string_char_at_nul.py` deliberately does
not pin `sorted` and names this doc as the record of the divergence.

## Why

A NUL is stored as the modified-UTF-8 pair `C0 80` (see `_c_escape` in `mojo/middle/types.py`).
String ordering compares bytes (`strcmp`-style), so `C0 80` sorts after every ASCII byte
(`0x00..0x7F`) and before `é` (`C3 A9`). Codepoint order requires `\x00` < `x`.

The same defect is expected for `<`, `>`, `<=`, `>=`, `min`, `max`, `sorted` and
`list.sort` on any str holding a NUL, and for a NUL compared against any non-ASCII character
whose lead byte is below `C0`. (`<` is now measured, not just expected: see the re-verify
above.)

## Next step

Make ordering comparisons on `char *` strings compare by codepoint when either side contains
`C0 80` (or always, via a decoding compare such as `mojo_str_cmp` in `runtime/fire_runtime.c`),
and route `<`/`sorted`/`min`/`max` through it. Test: add `print("\x00" < "x")` and
`print(repr(sorted("x\x00é")))` to a compiled program compared to CPython bytes — a new
program in `test_gimple_string_char_at_nul.py`, which already pins the iteration and
materialize family, or a sibling `test_gimple*.py`. Confirm the interpreter path too
(`python3 fire.py run`). Check the stdlib sort helpers for a bytewise comparator.
