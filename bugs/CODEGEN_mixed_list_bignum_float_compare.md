# CODEGEN: ordering and equality of a bignum list element against a float answer wrong in the compiled path

Status: open. Measured 2026-12-08 on `work/fix-gate-arms-extracted` (base
`cf55c387b`): `test_regress_int64_native_arith.py` fails the case
`int_float_cmp_operand_order` with **identical** output before and after the
`_lower_binary_tail` arm extraction (so the extraction did not cause it).
The case is in the `int64-native-arith` job, which is in `check` and `gate`.

## Measured state

The failing section of the case program (`test_regress_int64_native_arith.py`,
`int_float_cmp_operand_order`):

```python
vals = [9007199254740993, 9007199254740992.0]
print(vals[0] == vals[1])
print(vals[1] == vals[0])
print(vals[0] > vals[1])
print(vals[1] < vals[0])
print(vals[0] == 9007199254740992.0)
print(9007199254740992.0 == vals[0])
```

| line | CPython | compiled (`fire build`) | verdict |
|---|---|---|---|
| `vals[0] == vals[1]` | False | False | ok |
| `vals[1] == vals[0]` | False | False | ok |
| `vals[0] > vals[1]` | True | **False** | WRONG |
| `vals[1] < vals[0]` | True | **False** | WRONG |
| `vals[0] == 9007199254740992.0` | False | **True** | WRONG |
| `9007199254740992.0 == vals[0]` | False | **True** | WRONG |

Expected (the case's own expected string, tail): `True False True True False False True True False False`.
Actual: `True False True True False False False False True True`.

The four wrong rows are all element reads from a list that holds an integer
beyond 2**53 next to a double. The integer compares as if it were the
double's rounding (`9007199254740993 == 9007199254740992.0` answers True).
Whether the element arrives as a box, a tagged word or a plain `int64_t` is
not yet measured (see Next step).

The earlier int-vs-float fix (`5875b9c36`) and the ordering arm
(`5db7e22a7`) both target this area; this case was added to pin them and
does not pass on either.

## Relation to other docs

The unmarked-parameter bignum compare (fixed by b7251c460) is the **parameter** analogue: an
unannotated parameter that receives a bignum is never marked, so the
comparison runs on the box pointer. This doc is the **container-read**
analogue. Check whether the two share a root cause before fixing either.

## Root cause

Not yet established. Hypotheses to measure, in order:

1. The ordering arm (`_lbt_ordering_exact`, gated on `_word_may_be_box` /
   `_word_is_dyn` of the lowered operand) does not fire for a list-element
   read, so the comparison falls back to a native `_binop_into` on the
   element word.
2. The equality path (`_lbt_int_float_cmp` / `mojo_box_eq`) receives the
   element as a plain `int64_t` because the mixed-list element read does not
   carry the box/tag marks.

## Next step

1. `python3 fire.py --dump` the case program (or a 6-line copy of the block
   above) and read the C for the four rows. Look for `mojo_cmp_ord` /
   `mojo_box_eq` calls: their presence or absence on each row decides between
   hypotheses 1 and 2.
2. Fix at the level the dump points to (marking the element read, or the
   comparison gate consulting the list's kind evidence), not by special-casing
   the literal values.
3. Verify with `python3 test_regress_int64_native_arith.py` (the
   `int_float_cmp_operand_order` row must pass; the other rows must not
   regress) and `python3 test_gimple_arms_extracted.py`.
