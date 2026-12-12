# CODEGEN: an `Int64`-annotated loop accumulator never wraps (fw evidence does not reach loop locals)

## Status (2026-12-12 — filed from rustbench Phase 0 measurement; not fixed)

Found while building the `arith/i64_add_wrap` seed case for
`docs/rust-parity-performance-plan.md`: there is today **no spelling in
Python source for a wrapping fixed-width loop accumulator**. Every form
below was compiled with `fire.py build -O2` and printed the *unbounded*
answer (measured 2026-12-12, gcc-mp-15, arm64):

```python
def f(n: Int64) -> Int64:            # plain locals from Int64(...)
    acc = Int64(0); i = Int64(0)
    while i < n:
        acc = acc * Int64(3) + Int64(1)
        i = i + Int64(1)
    return acc
# f(100) -> 257688760366005665518230564882810636351053761000 (unbounded)
# wrapping i64 answer would be       -1492311422768772632
```

Variants measured with the same unbounded result: `var acc: Int64`
annotation, and an explicit narrowing cast per iteration
(`acc = Int64(acc * Int64(3) + Int64(1))`). Direct probes also showed
`Int64(2**62) << Int64(2)` prints `18446744073709551616` (2^64), i.e.
shifts on `Int64` values are bignum shifts, not fixed-width shifts.

The fw-contract that *does* hold (BUG-2026-035 family): `+ - *` on two
operands proven plain int64 — a fitting constant or a fixed-width
**parameter** — emits native C (`test_regress_int64_native_arith.py`).
What is missing is propagation of that evidence to loop-carried locals
whose every definition is fw-preserving (the same shape as the landed
single-store-const-local and module-global analyses, one lattice step
further: a small fixpoint over the function's stores).

## Why it matters beyond correctness-of-dtype

1. **Semantics:** `Int64` is a fixed-width dtype; an annotated local
   that silently becomes a bignum diverges from the dtype contract
   (Mojo's `Int64` wraps). Unannotated Python ints staying unbounded
   is correct and untouched by any fix here.
2. **Performance (rustbench G7):** the masked-recurrence workaround
   (`& 0xFFFF...` per iteration) is the only spelling today, and it
   costs a bignum op + mask per step against Rust's single register
   op — measured as the `arith/i64_add_wrap` row once the case lands
   in masked form. This is *the* scalar canary of the parity plan.

## Next step

1. Extend fw evidence with a whole-function store analysis: a local
   whose every store is fw-preserving (param/const/fw-temp operands,
   no foreign-kind store, no nested-def capture) is fw-evidenced at
   every read — the `_fw_const_locals` machinery
   (`mojo/middle/boundnames.py`) is the template; loop-carried is the
   new part (iterate to a fixpoint or admit only the closed set:
   init fw + body stores fw).
2. Apply the same evidence to `<<`/`>>` on fw operands (native C
   shift, count masking per C semantics vs Python negative-count
   ValueError — the existing `_bi_shl` contract in README 2026-12-06
   governs the bignum arm; the fw arm follows the dtype).
3. Pin: the probe above (wrapping answer), the rustbench
   `i64_add_wrap` case in unmasked form, and
   `test_regress_int64_native_arith.py` extended with a loop shape.
   Corpus watch: `flow/20` (unannotated loop must stay unbounded).
