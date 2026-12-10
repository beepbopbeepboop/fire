# LAND-codegen-bignum-coercion-site-gaps-part2: `int(float)` is exact past int64 and raises for inf/NaN

Part 2 of 4 of the split replan of
`bugs/hard/LAND-codegen-bignum-coercion-site-gaps.md` (the LAND decision for
branch `work/bug-codegen-bignum-coercion-site-gaps`). The underlying sweep is
`bugs/CODEGEN_bignum_coercion_site_gaps.md`.

## Goal

In the compiled path, `int(x)` on a double operand truncates toward zero while
the value fits in int64, and past ±2^63 it produces the double's **exact**
integer (an 'I' box) instead of saturating at the int64 boundary.
`int(inf)`/`int(-inf)` raise `OverflowError`; `int(nan)` raises `ValueError` —
matching CPython, with `int(2.7)`/`int(-2.7)` controls unchanged.

## Current behaviour (measured on master, 2026-12-09)

The fix this part pins is already on master (landed from
`work/bug-codegen-bignum-coercion-site-gaps`, commit c4e54abe5). Re-measured:
the named regression test below passes, `PASS gimple_int_of_float_bignum_exact`.
Before the fix the compiled conversion was a raw C `(int64_t)` cast, which
saturates for an out-of-range double: `int(1e300)` answered INT64_MAX,
`int(-1e300)` INT64_MIN and `int(1e30)` lost its last digits, all exit 0;
inf/NaN had no raises at all. The site is "any double outside ±2^63", not a
1e300 special case: `int(1e30)` (31 digits) was wrong the same way. CPython
answers the double's exact value (1e300 is 301 digits).

## Acceptance

This program, compiled **and run**, prints exactly what CPython prints:

```python
def main():
    print(int(2.7), int(-2.7))
    print(int(1e30))
    print(int(-1e30))
    print(int(1e300))
    print(int(-1e300))
    try:
        print(int(float("inf")))
    except OverflowError:
        print("inf OverflowError")
    try:
        print(int(float("-inf")))
    except OverflowError:
        print("-inf OverflowError")
    try:
        print(int(float("nan")))
    except ValueError:
        print("nan ValueError")
main()
```

## Done when

`python3 -c "import test_gimple_runner as t; t.test_gimple_int_of_float_bignum_is_exact_and_raises_matches_cpython()"`

prints `PASS  gimple_int_of_float_bignum_exact`. Do **not** run all of
`test_gimple_runner.py`; this single function is the whole subject. Cost about
a few seconds, well under 1 GB. If it is already green the fix is upstream —
delete this doc with a commit saying so; if it goes red, fix it at the root
cause below.

## Implementation notes

- `mojo_int_of_double(double v)` (`runtime/fire_runtime.c`, declared
  `runtime/fire_runtime.h`) truncates while the value fits in int64 and
  otherwise runs the value through the bigint constructor
  (`mojo_bigint_from_double_bits`), keeping an 'I' box when it does not fit;
  inf raises `OverflowError`, NaN `ValueError`. The fit-failure path must box,
  never clamp — a clamp is the defect.
- The call lowering in `mojo/backend_gimple/emit_calls.py` (the `int(...)` arm
  on a `'d'` operand) routes through `mojo_int_of_double`; do not reintroduce
  a direct C cast there.

## Out of scope

- `int(<str>)` and `int(<int>)` (already exact; the stage-1 producer).
- The other three coercion sites (parts 1, 3, 4 of this replan).

## Status

Filed 2026-12-09 as part 2 of the split replan. Measured green on master
(when this doc was filed); confirm with the Done-when command before closing.
