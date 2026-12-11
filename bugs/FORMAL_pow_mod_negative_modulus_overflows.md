# FORMAL: `operator.pow_mod` with a negative modulus still stops on the wide product

Found 2026-12-11 while fixing the positive-modulus intermediate-product overflow
in `pow_mod` (fixed in affd9b122: positive moduli reduce at every multiply
through `_mul_mod`).

## What is still true

`formal/hostmods/operator.mojo::_mul_mod` returns the plain `(a * b) % m` when
`m < 0`, because the doubling argument that keeps every value in `[0, m)` does
not apply to a negative modulus. So `pow_mod(a, b, m)` with a large-magnitude
negative `m` forms the unreduced product, and the image stops on the target's
`*` overflow check when that product leaves the word, even where CPython's
answer fits.

Not yet measured on the image. The expected shape is the same as the positive
case: CPython's `pow(4000000000, 2, -5000000000)` is a value in `(-5000000000, 0]`
and the image stops on `base * base`.

## Exact next step

1. Measure: build `operator.pow_mod(4000000000, 2, -5000000000)` through
   `python3 fire.py build --formal --no-prove` and run the image; confirm the
   stop and that CPython's answer fits.
2. Make `_mul_mod` reduce for `m < 0` with the same compare-and-subtract scheme,
   mirrored: keep the operands in `(m, 0]` and add/double towards `m`, then
   normalise the result to CPython's sign convention. Add the row to
   `OP_POW_MOD` in `test_formal_core_hostmods.py` and run
   `python3 test_formal_core_hostmods.py op` under `python3 tools/memslot.py --gb 8`.
