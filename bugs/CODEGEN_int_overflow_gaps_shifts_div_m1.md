# CODEGEN: the compiled path answers `1 << 63`, `1 << 64` and `INT64_MIN // -1` WRONG (exit 0) — bignum coverage stops at `+ - * **`

Status: open. Measured 2026-12-06 on master (after 74a87cd62).

## Measured state

| shape | CPython | `fire build` (compiled) | verdict |
|---|---|---|---|
| `1 << 63` | 9223372036854775808 | **-9223372036854775808** | WRONG |
| `1 << 64` | 18446744073709551616 | **1** | WRONG |
| `-9223372036854775808 // -1` | 9223372036854775808 | **-9223372036854775808** | WRONG |
| `2 ** 100` | 1267650600228229401496703205376 | 1267650600228229401496703205376 | ok |
| `3 ** 40` | 12157665459056928801 | 12157665459056928801 | ok |
| `x=1; for 40: x=x*3` | 12157665459056928801 | 12157665459056928801 | ok |

Reproduce:

```mojo
def main():
    print(1 << 63)
    print(1 << 64)
    print(-9223372036854775808 // -1)
```

All three wrong answers exit 0 — the silent-wrong-value class, not a crash.

## Root cause

`bugs/CODEGEN_arbitrary_precision.md` stages 1-2 made `+ - * **` (and the
`int(str)` producer) overflow-check and box to the 'I' bignum — the last
three rows above are stage 2 working. The uncovered sites:

1. **`<<` / `>>` emit raw native C** (the bitwise tail arm — `t = lv << rv`
   style). Signed shift overflow is C UB; a shift count >= 64 is C UB and
   the hardware masks it (x86 masks by 63 — that is the `1` in row 2).
   CPython: unbounded result.
2. **`__mojo_floordiv` / `__mojo_floormod` (fire_runtime.h:2841/2853)**
   compute `a / b` / `a % b` on the plain path with no `INT64_MIN / -1`
   guard. That division is UB in C — x86 traps (SIGFPE), arm64 returns
   `INT64_MIN` (the wrong answer in row 3). CPython: 2**63, a bignum.
   (`mojo_int_divisor` checks ZERO, not -1.)
3. The same `-1` divisor reaches `%` (`__mojo_floormod`) identically:
   `INT64_MIN % -1` is UB; CPython says 0.

Note what is ALREADY sound: `_fw_lit_divmod` (the BUG-2026-035 B arm)
excludes literal `-1` and `0` divisors by gate, so the new native divmod
path never emits the UB division — the hole is the runtime helper and the
non-literal-divisor path through it.

## Expected behavior

Unannotated sites match CPython (bignum box on overflow) — the value model
`tools/pydiff_corpus/` pins and stages 1-2 established. Fixed-width-
EVIDENCED sites (the `_fw_evidenced_operand` contract: annotated
`Int64`/`Int32`/... params and constants) keep the wrapping contract,
exactly as the `+ - *` arm does — real Mojo refuses an out-of-dtype value
at the call site, so wrapping IS the dtype's semantics there.

## Fix plan

Runtime (`runtime/fire_runtime.{c,h}`):

1. Bignum shift support on `MojoBigInt`: `mojo_bigint_shl` / `sar`
   (limb-level, or `mul` by `2**b` via the existing pow — the limbs are
   base-1e9, so a limb-level shift is the cleaner add). Check what
   `_bi_*` already covers before adding.
2. `__mojo_shl(a, b)` / `__mojo_sar(a, b)` static-inline helpers, the
   `__mojo_floordiv` shape: box-probe first (a boxed operand routes to the
   bignum path — `mojo_mul_word`-style), then the plain path with overflow
   detection: for `|b| < 64`, `r = a << b; if (r >> b != a)` -> overflow
   (arithmetic-shift round-trip); for `b >= 64`: `a == 0` -> 0, else
   bignum (`__mojo_sar`: `a == 0` -> 0, `a == -1` -> -1, else bignum);
   for `b < 0` Python raises `ValueError` — match the runtime's existing
   bad-operand raiser.
3. `__mojo_floordiv` / `__mojo_floormod`: guard `a == INT64_MIN && b == -1`
   -> bignum `2**63` (floordiv) / `0` (floormod) BEFORE the division.

Codegen (`mojo/backend_gimple/emit_exprs.py`):

4. Route `<<` / `>>` through the helpers when the operands are NOT
   fw-evidenced (the same gate shape as the `+ - *` arm); fw-evidenced
   sites keep native C (contract: wrapping is the dtype's semantics).
   Constants fold where the folder covers them (it does not cover `<<`
   today — `eval_const_int` has no bitwise arms; folding `1 << 63` at
   compile time via the shared folder is an optional tightening, and if
   done must respect the same fit/decline rule).

## Tests that prove the fix

- New `tools/pydiff_corpus/` rows (compiled vs CPython): `1 << 63`,
  `1 << 64`, `INT64_MIN // -1`, `INT64_MIN % -1`, `(-2**63) >> 64`,
  `1 << 63` via a parameter (non-literal), a negative shift count (the
  ValueError row). pydiff stays 288+N OK.
- `test_regress_int64_native_arith.py` gains the same shapes as build+run
  value cases (it is the registered home for this bug family).
- The fw-evidenced contract row: an `Int64`-annotated param shifted past
  63 wraps (documented, pinned) — the contract, not CPython, is the answer
  there, exactly as for `+ - *`.
- `test_runtime_diff` parity rows for the shift/-1 shapes — the
  interpreter int64-wrap divergence has landed (2026-12-06), so the only
  thing left between this fix and full engine parity is this doc's own
  (the two docs' tables must converge to one column).