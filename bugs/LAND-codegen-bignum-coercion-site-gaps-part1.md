# LAND-codegen-bignum-coercion-site-gaps-part1: `chr()` rejects out-of-range code points instead of printing a garbage byte

Part 1 of 4 of the split replan of
`bugs/hard/LAND-codegen-bignum-coercion-site-gaps.md` (the LAND decision for
branch `work/bug-codegen-bignum-coercion-site-gaps`). The underlying sweep is
`bugs/CODEGEN_bignum_coercion_site_gaps.md`.

## Goal

In the compiled path, `chr(x)` for any `x` outside CPython's code-point range
`0..0x10FFFF` raises a **catchable** `ValueError` with CPython's message
(`chr() arg not in range(0x110000)`), and `chr(<float>)` raises `TypeError` —
never a silently wrong byte with exit 0. `chr(65)` and `chr(0)` keep
answering `A` and `0`.

## Current behaviour (measured on master, 2026-12-09)

The fix this part pins is already on master (landed from
`work/bug-codegen-bignum-coercion-site-gaps`, commit c4e54abe5). Re-measured:
the named regression test below passes, `PASS gimple_bignum_chr_bounds`
(peak 0.3 GB). Before the fix, `mojo_chr` was a bare
`mojo_char_to_str((char)code)` with no check: `chr(2 ** 100)` printed the low
byte of the bignum box's pointer and `chr(-5)` printed `0xFB`, both exit 0, so
a `try/except ValueError:` around either never caught.

## Acceptance

This program, compiled **and run**, prints exactly what CPython prints:

```python
def main():
    print(chr(65))
    print(ord(chr(0)))
    try:
        print(chr(2 ** 100))
    except ValueError:
        print("huge ValueError")
    try:
        print(chr(-5))
    except ValueError:
        print("negative ValueError")
    try:
        print(chr(0x110000))
    except ValueError:
        print("bound ValueError")
    try:
        print(chr(2.5))
    except TypeError:
        print("float TypeError")
main()
```

(`chr(0)` is read back through `ord` because a one-character NUL cannot be
printed through the C string path.)

## Done when

`python3 -c "import test_gimple_runner as t; t.test_gimple_bignum_chr_bounds_match_cpython()"`

prints `PASS  gimple_bignum_chr_bounds`. Do **not** run all of
`test_gimple_runner.py`; this single function is the whole subject. Cost about
a few seconds, well under 1 GB. If it is already green the fix is upstream —
delete this doc with a commit saying so; if it goes red, fix it at the root
cause below.

## Implementation notes

- `mojo_chr(int64_t code)` (`runtime/fire_runtime.c`, declared
  `runtime/fire_runtime.h`) rejects `code < 0 || code > 0x10FFFF` with
  CPython's `ValueError`; the range check runs on the VALUE, never on an 'I'
  box's word, so a bignum argument cannot leak its box address as a code
  point.
- The call lowering (`mojo/backend_gimple/emit_calls.py`, the `chr` arm)
  boxes a double argument so its kind survives the call to `mojo_chr`, which
  is what makes `chr(2.5)` a `TypeError` rather than a silent truncation.
- `ord` needs no sibling part: its argument is a one-character string, so a
  bignum cannot reach it.

## Out of scope

- Lazy `range` semantics (direction 2 of the sweep) — an owner's feature
  decision tracked in `bugs/CODEGEN_bignum_coercion_site_gaps.md`, not here.
- The other three coercion sites (parts 2–4 of this replan).

## Status

Filed 2026-12-09 as part 1 of the split replan. Measured green on master
(when this doc was filed); confirm with the Done-when command before closing.
