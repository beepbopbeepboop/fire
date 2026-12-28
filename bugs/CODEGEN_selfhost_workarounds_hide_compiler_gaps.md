# CODEGEN: compiled-path gaps worked around in the compiler's own source

Found 2026-12-27 while making the self-built compiler's `--dump` match. Each was
avoided in the compiler's source or left alone; user programs can still hit them.

## Status 2026-12-27: not fixed

1. A compiled `re.sub` callback receives the matched text, not a match object
   (`m.group(1)` raises `AttributeError`).
2. A module passed as a value becomes `0`.
3. A tuple dict key stored through an untyped variable keeps only its text.
4. `str()` of a string passed into a parameter defaulting to `None` crashes with
   `POINTER_BEING_FREED_WAS_NOT_ALLOCATED`.
5. A function that can return `None` or an int: its returned `0` reads as `None`
   (CPython prints `2`, compiled prints `3` in the program that found it).

Next step: one `tools/ratchet_cases/` program per item, then fix them one at a time.

Done when: all five cases match CPython.
