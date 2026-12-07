# CODEGEN: `& | ^ ~` on unbounded ints compute on the box POINTER — `(2 ** 100) & 255` prints 128

Status: open. Measured 2026-12-06 on master (after the shift/div-mod
overflow landing of the same day). Same family as the ordering-comparison
gap fixed the same day (the comparison tail now routes may-be-box
orderings through `mojo_cmp_ord`): the bignum operator
sweep stopped at `+ - * **` (arbitrary-precision stages 1-2) and the
bitwise operators were never carried over.

## Measured state

| shape | CPython | `fire build` (compiled) | verdict |
|---|---|---|---|
| `(2 ** 100) & 255` | 0 | **128** | WRONG — the pointer's low byte |
| `(2 ** 100) \| 1` | 1267650600228229401496703205377 | **512460482049** | WRONG — pointer arithmetic |
| `(2 ** 100) ^ 255` | 1267650600228229401496703205631 | **512460481823** | WRONG — pointer arithmetic |
| `~(2 ** 64)` | -18446744073709551617 | **-506248419809** | WRONG — `-(pointer)-1` |
| `~(2 ** 100)` | -1267650600228229401496703205377 | **-506248419873** | WRONG — `-(pointer)-1` |
| `-(2 ** 100)` | -1267650600228229401496703205376 | same | ok — unary minus is 'I'-aware (`mojo_neg_word`, stage 1) |

Every WRONG row exits 0 — the silent-wrong-value class. The answers are
the heap ADDRESS of the 'I' box operated on as an integer, which is why
they look like unrelated numbers and move between runs.

Reproduce:

```mojo
def main():
    print((2 ** 100) & 255)
    print((2 ** 100) | 1)
    print((2 ** 100) ^ 255)
    print(~(2 ** 64))
```

The interpreter answers all of them correctly (`& | ^` and unary `~` had
their int64 wraps removed 2026-12-06; the shapes were never wrapped
shapes to begin with — the gap is compiled-only).

## Root cause

`& | ^` on plain int words lower to native C bitwise ops, and the
may-be-box operand coercion (`_lower_binary`'s bitwise-beside-an-int
arm) reads the box as its integer. For an 'I' box that read WAS the limb
vector pointer until 2026-12-06, when `mojo_box_int` learned to keep the
box (the shift fix's en-route defect — the coercion site emitted
`mojo_box_int(_t)` of the `**` result and the shift then computed on the
address). Keeping the box fixes the SHIFT shapes (they route through
kind-dispatched helpers), but native C `& | ^` on a box word is still the
pointer, and there is no helper for these operators yet. `~` has the same
shape: native C `~` of the operand word.

## Expected behavior

CPython's bitwise ops on unbounded ints, including negative operands,
which behave as INFINITE two's complement (`-1 & x == x`, `-2 & 255 ==
254`, `-1 | 0 == -1`). `~x == -x - 1` exactly, for every Python int.

## Fix plan

1. **`~` is the cheap one and should land first**: `~x == -x - 1` holds
   exactly, so `~` on a may-be-box word routes through the existing
   `mojo_neg_word` + the word subtract (or a small `mojo_bnot_word`
   wrapper) — no new limb math, and the fw-evidenced sites keep native C
   `~` (the contract; a contract word is never an 'I' box).
2. **`& | ^`**: new kind-dispatched word helpers (`mojo_and_word` /
   `mojo_or_word` / `mojo_xor_word`, or one op-parameterized helper in
   the `mojo_shl_word` shape). Plain words: native C fast path. 'I'
   operand: the limbs are base-1e9, so a digit-wise bitwise op is NOT
   available — the real work is a base conversion (limbs to base-2**32 or
   2**64 words, the op, back to base-1e9) plus the infinite two's
   complement sign semantics on top (sign-extend to the operand width,
   op, re-sign). The shift helpers' round-trip overflow detection is the
   template for the plain path; the result boxes through `_bi_result`
   like every other helper's.
3. Codegen: route `& | ^ ~` where an operand may-be-box / is dyn through
   the helpers, mirroring the shift arm's gate in `_lower_binary_tail`
   (fw-evidenced-by-contract sites keep native C; a constant is a value,
   not a contract).

## Tests that prove the fix

- New `tools/pydiff_corpus/` rows: the measured table + negative-operand
  rows (`-2 & 255`, `-1 | 0`, `-1 ^ -1`, `~(-2 ** 64)`) + a small-operand
  regression (`12 & 10` shapes that flow/21 already pins). pydiff stays
  289+N OK.
- `test_runtime_diff`: the bitwise shapes join the unbounded-int program
  (three engines) once the compiled path lands.
- The fw contract row: an `Int64`-annotated parameter keeps native `& | ^`
  (dump-shape assertion), exactly as `fw_shift_contract` pins for shifts.