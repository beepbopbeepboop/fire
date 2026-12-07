# CODEGEN: `& | ^ ~` on unbounded ints compute on the box POINTER — `(2 ** 100) & 255` printed 128

Status: **fixed 2026-12-07** (was open; measured 2026-12-06 on master after
the shift/div-mod overflow landing of the same day). Same family as the
ordering-comparison gap fixed the same day (the comparison tail now routes
may-be-box orderings through `mojo_cmp_ord`): the bignum operator sweep
stopped at `+ - * **` (arbitrary-precision stages 1-2) and the bitwise
operators were never carried over.

## Measured before (2026-12-06)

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

## Measured after (2026-12-07, current tree)

The same four shapes, built and run against the fixed tree, exit 0 and
print CPython's values exactly:

| shape | CPython | `fire build` (compiled) | verdict |
|---|---|---|---|
| `(2 ** 100) & 255` | 0 | 0 | ok |
| `(2 ** 100) \| 1` | 1267650600228229401496703205377 | 1267650600228229401496703205377 | ok |
| `(2 ** 100) ^ 255` | 1267650600228229401496703205631 | 1267650600228229401496703205631 | ok |
| `~(2 ** 64)` | -18446744073709551617 | -18446744073709551617 | ok |

Beyond the table: a 518-expression fuzz corpus
(`tools/pydiff_corpus/min/big_int_bitwise.py`, random `& | ^ ~` over
big/negative/small ints, compared to CPython by `tools/pydiff.py`) is
OK; a loop program that shifts, ands, xors, floor-divides and mods the
same 2**200 operand repeatedly (plus negatives, `2**1000`, and
comparisons of the bitwise results) diffs clean against CPython
(`/tmp/fuzz3b`); and `test_regress_int64_native_arith.py` is 24/24 with
the bitwise rows pinned by value and by emitted shape.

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

Two more defects in the bignum layer were found while proving the fix
(the routing is not enough on its own — the operands themselves were
being converted wrong, and one helper freed the wrong pointer):

1. **`_bi_bit_words` (the BigInt→64-bit-word conversion the bitwise
   helpers use) built the word array in the wrong order.** Limbs are
   stored low-to-high, but the copy iterated the source limbs forward,
   while Horner's method consumes the most significant first (`d0 + d1*B +`
   as `((d_{n-1})*B + d_{n-2})*B + ...`). Forward order computes
   `d0*B + d1` and scrambles the value — the pre-fix probe `x & 255`
   answered 0 where CPython gives 243. Its `c2 >>= 64` tail loop could
   also shift a 30-bit word by 64; the `c2 < 2**30` invariant makes the
   loop one word at most, so the tail is now a straight `c2 = 0`.
2. **`_bi_words_to_bi` under-allocated the result**: `n + 2` limbs where
   the true width needs `floor(19.27*n/900) + 1` (n 64-bit words ≈ 64n
   bits, base 1e9 limbs). For n >= 5 the op wrote past the allocation
   and the process died with SIGBUS (exit 138) — the `2**300` fuzz
   crashed there before it printed anything. Now `(1927*n)/900 + 2`.
3. **The shift/divmod helpers freed the box's OWN limb vector**
   (`_bi_of_word` returns the 'I' vector borrowed, but the helpers freed
   it unconditionally). Shifting the same big operand twice — or shifting
   it after another operation used it — left the box dangling and the
   next use crashed with "pointer being freed was not allocated"
   (`x >> 7` twice). The arithmetic helpers already had the correct
   rule (free only what you own); the shift/divmod ones now use it via
   `_bi_word_is_big`.

## Expected behavior

CPython's bitwise ops on unbounded ints, including negative operands,
which behave as INFINITE two's complement (`-1 & x == x`, `-2 & 255 ==
254`, `-1 | 0 == -1`). `~x == -x - 1` exactly, for every Python int.

## Fix

1. **`~` routes to `mojo_bnot_word`** (a new kind-dispatched helper:
   `~x == -x - 1` exactly, so an 'I' box negates its vector and subtracts
   one via the limb path instead of complementing the box's WORD — the
   pointer, for an 'I'). Plain words keep native C `~`.
2. **`& | ^` route to new kind-dispatched helpers** `mojo_and_word` /
   `mojo_or_word` / `mojo_xor_word` (one `_bi_bit_word` with an op
   parameter, in the `mojo_shl_word` shape). Plain/word operands take a
   native C fast path; an 'I' operand goes through base-1e9 limbs →
   64-bit words → the digit op → back to base-1e9, with the infinite
   two's complement sign extension (the helper sign-extends the operands
   to the result width, ORs/ANDs/XARs the words, and re-signs).
   Results box through `_bi_result` like every other helper's.
3. Codegen: `~` routes at the may-be-box/dyn site in `_lower_binary`
   (the `~` arm), and `& | ^` at the may-be-box/dyn arm in
   `_lower_binary_tail` (mirroring the shift arm's gate). fw-evidenced
   contract words keep native C `~`/`& | ^` — a contract word is never
   an 'I' box — so the annotated-parameter rule is unchanged.
   Bitwise results are marked dyn/boxed so downstream arithmetic keeps
   the kind tracking.
4. Runtime: the shift/divmod helpers free only vectors they own
   (`_bi_word_is_big` for the borrowed 'I' case), the bitwise helper's
   error/failure paths follow the same rule, and `_bi_bit_words` iterates
   the limbs most-significant-first with the one-word tail; the
   words→BigInt allocation uses `floor(19.27*n/900) + 2`.

## Tests that prove the fix

- New `tools/pydiff_corpus/min/big_int_bitwise.py` — 518 random
  bitwise/inversion expressions over big/negative/small ints, built as
  print statements and compared to CPython by `tools/pydiff.py` → OK.
  The ratchet (`tools/pydiff_ratchet.py --update`) grew
  `tools/pydiff_ok.txt` by 104 entries (pure additions, no removals),
  including this program.
- `test_regress_int64_native_arith.py` (24/24 PASS):
  - `bitwise_bignum_routes` — the doc's shapes + negative operands,
    values and shape (`mojo_and_word`/`mojo_xor_word` present, no native
    `*_word` on a box);
  - `narrow_bitwise_shift_coercion` — an `UInt8` operand beside a big
    shift routes through `mojo_xor_word` (the old invalid
    `double ^ double` shape is gone);
  - `bitwise_annotated_param_native` — an `Int64`-annotated parameter
    keeps NATIVE C on `& | ^ ~` (dump-shape assertion), the fw contract
    intact;
  - `bitwise_plain_local_native` — plain local words stay native;
  - `unbounded_shift_reuse` (new) — the shift/divmod double-free: shift,
    xor, floordiv and mod the same `2**200` box twice plus a chained
    `y >> 50`, exact values, and the helper names present in the dump;
- `test_runtime_diff.py --case int_overflow_unbounded` — extended with 27
  bitwise prints (with a comment block citing this doc) → PASS (three
  engines).
- End-to-end: `/tmp/fuzz3b` (loop of `^`, `>>`, `&`, `//`, `%` on
  `2**100`/`2**200`, negative bigints, `~`, `2**1000` rows) builds,
  exits 0 and diffs clean against CPython.
- `test_gimple.py`: 39 passed. (The 6 `ERROR at setup` entries are
  pre-existing parametrization artifacts — the `name`/`mojo_src`
  parameters have no fixture — and are unrelated to this change.)

Residual notes: a program that is genuinely ill-typed (e.g. a float
`>> int`) still raises `TypeError` from the compiled path, as the
interpreter does — that is not a crash and not part of this fix.