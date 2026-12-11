# FORMAL: `operator.pow_mod` stops on an intermediate product whose modular answer fits

Found 2026-12-11 while fixing the `op` group's `pow` loop (same shape: an
unreduced intermediate past the word on an answer that fits). **Not fixed
there** — this is a defect in `pow_mod`, and the group's `OP_POW_MOD` corpus has
only small moduli.

## What was run, what was seen

    import operator

    def main() -> int:
      printf("%lld", operator.pow_mod(4000000000, 2, 5000000000))
      return 0

`python3 fire.py build --formal --no-prove -o op_powmod op_powmod.mojo`, then
the image:

    OverflowError: this program's `*` left the signed 64-bit range this target
    has for an integer (-9223372036854775808 .. 9223372036854775807), and the
    word wrapped instead. ...
    exit 1

Measured on arm64; the run-time `*` check is on both backends, so x86-64 stops
the same way.

## Expected

`0`. CPython's `pow(4000000000, 2, 5000000000)` is `0`, and the whole point of a
modular power is that the answer — `a % m` reduced at every step — is in
`[0, m)`, which fits the word for every `m` this target has. What does not fit
is the unreduced `base * base = 1.6e19` (`> INT64_MAX`) that the loop computes
before reducing, so the target stops on an operation whose answer fits. The
module docstring used to claim those products never leave the word; it now
records the limit and names this doc.

## Exact next step

1. Add a module-private `_mul_mod(a, b, m)`, with both operands in `[0, m)` and
   `m > 0`, that reduces as it multiplies: `result = 0`, `x = a`,
   `y = b`; for each bit of `y`, add `x` into `result` with a
   compare-and-subtract (`if result >= m - x: result = result - (m - x)` else
   `result = result + x`) and double `x` the same way. Every value stays in
   `[0, m)` at every step, so neither the sum nor the double can leave the
   word; it is O(64) iterations and needs no 128-bit type.
2. Replace `result * base` and `base * base` in `pow_mod` with `_mul_mod`
   calls; keep the existing `% m` normalisation, the `m == 0` status and the
   negative-exponent status.
3. Add rows with `m > 2**32` to `test_formal_core_hostmods.py`'s `OP_POW_MOD`:
   `(4000000000, 2, 5000000000)` (CPython 0) and
   `(4000000000, 3, 9223372036854775783)` (CPython 8367705022909248951,
   measured). The group's expected side is CPython's own `pow(a, b, m)`, so the
   rows need no written-down constant. Run `python3 test_formal_core_hostmods.py
   op`; both backends build in that group.
4. Delete this doc in the commit where that group passes.

## Done when

    python3 tools/memslot.py --gb 8 --label hostmods -- python3 test_formal_core_hostmods.py op

reports `1/1 groups passed`, with the two `m > 2**32` rows above in
`OP_POW_MOD`; both backends are built by that group.
