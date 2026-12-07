# CODEGEN: ordering comparisons on unbounded ints compare the box POINTER — `2 ** 100 > 2 ** 99` prints False

Status: open. Measured 2026-12-06 on master (after the shift/div-mod
overflow landing of the same day).

## Measured state

| shape | CPython | `fire build` (compiled) | verdict |
|---|---|---|---|
| `2 ** 100 > 2 ** 99` | True | **False** | WRONG |
| `2 ** 100 < 2 ** 99` | False | **True** | WRONG |
| `2 ** 100 >= 2 ** 99` | True | **False** | WRONG |
| `x = (-2) ** 101` then `x < 0` | True | **False** | WRONG |
| `5 < x` (x the negative bignum above) | False | **True** | WRONG |
| `2 ** 100 > 5` | True | True | ok — heap-order COINCIDENCE |
| `2 ** 100 <= 2 ** 100` | True | True | ok — coincidence (equal values; the left box is allocated first, so the lower pointer answers `<=` True) |
| `2 ** 100 == 2 ** 99`, `!=` | False, True | same | ok — equality is 'I'-aware (`mojo_box_eq`, arbitrary-precision stage 1) |
| `max(2 ** 100, 5)`, `min(...)` | exact | exact | ok |

Every WRONG row exits 0 — the silent-wrong-value class. The two "ok" rows
are NOT evidence of soundness: a pointer comparison answers by heap
ADDRESS, so its verdict flips with allocation order. The rows above that
look right are exactly the ones where heap order coincides with value
order (left operand evaluated first, heap growing up); a different
allocation pattern flips them.

Reproduce:

```mojo
def main():
    print(2 ** 100 > 2 ** 99)
    print(2 ** 100 < 2 ** 99)
    x = (-2) ** 101
    print(x < 0)
    print(5 < x)
```

The interpreter answers all four correctly (its `//`, `%`, `>>` were
always bare Python and the comparison ops were never wrapped — the
int64-wrap fix of 2026-12-06 removed the wraps from `+ - * ** & | ^ <<`
and unary `- ~`, which this doc's shapes do not touch).

## Root cause

The ordering comparisons (`<`, `<=`, `>`, `>=`) on words that may be an
'I' box lower to NATIVE C word comparison — the two box POINTERS compared
as integers, or a pointer against a plain word. The runtime half already
exists and is unused: `mojo_cmp_word` (runtime/fire_runtime.c, "orders
two words including 'I' boxes and double boxes", answers -1/0/1, "the
caller compares the answer with zero") was added with the bignum
consumers and is registered in `mojo/middle/rt_sigs.py` — but NO codegen
site calls it (the only mention under `mojo/` is the signature table).
The arbitrary-precision doc's stage-2 entry named this exact residual:
"it is the runtime half a box-aware `<`/`>` needs (the remaining consumer
sweep the plan names)". `_tagged_cmp_select` covers the TAGGED-word case
and its int arm has the same pointer gap for 'I' (its double arm asks
`mojo_float_cmp_select`, which is 'd'-aware).

## Expected behavior

CPython's ordering of two unbounded ints, and of an int against a double
box (Python compares them exactly — no rounding to double first). This is
the value model `tools/pydiff_corpus/` pins and arbitrary-precision stages
1-2 established; only the comparison operators were never swept.

## Fix plan

1. Codegen: route an ordering comparison whose operand may-be-box / is a
   dynamic word through `mojo_cmp_word` + compare-with-zero (`<` is
   `cmp < 0`, `>=` is `cmp >= 0`, ...). Gate per operand on
   `gen._word_may_be_box` / `gen._word_is_dyn` — a plain int word keeps
   native C (exact for plain words; no contract question arises, because
   comparisons never overflow, so the fw-evidence gate the arithmetic arms
   need does NOT apply here).
2. `_tagged_cmp_select`'s int arm: same reroute for the tagged case, and
   make the tagged and untagged paths agree on the 'd'-box and int-vs-
   float mixed shapes (`mojo_cmp_word` already claims to answer them —
   check its mixed-int/float arm against CPython's exact int/float
   comparison before trusting it).
3. `max`/`min` are already correct — verify they stay correct through the
   reroute (they may compare at a different site; do not regress them).

## Tests that prove the fix

- New `tools/pydiff_corpus/` rows: the measured table's shapes —
  bignum-vs-bignum in BOTH orders (so a heap-order coincidence cannot
  pass), negative bignum vs 0, bignum vs plain int on both sides, the
  `==`/`!=`/`max`/`min` rows as regressions. pydiff stays 289+N OK.
- `test_runtime_diff`: the ordering shapes join `int_overflow_unbounded`
  (three engines — the interpreter is already right, so the row fails
  until the compiled path lands).
- A dump-shape assertion (test_gimple or test_regress): a may-be-box
  comparison emits `mojo_cmp_word`; a plain-int comparison keeps native C.