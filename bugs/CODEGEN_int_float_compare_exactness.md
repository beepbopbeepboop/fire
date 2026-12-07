# CODEGEN: int-vs-float comparisons round the int to a double — `2 ** 53 + 1 > 9007199254740992.0` prints False

Status: open. Measured 2026-12-06 on master (after the cmp-order landing of
the same day). Found while pinning the 2026-12-06 cmp-order fix: the shape below never reaches the kind-dispatched comparison helper
(both sides fold to plain literals), so it rides the native C promotion —
the pre-existing exactness gap the helper's own 'd' arm documents as
"native double semantics".

## Measured state

| shape | CPython | `fire run` (interp) | `fire build` (compiled) | verdict |
|---|---|---|---|---|
| `2 ** 53 + 1 == 9007199254740992.0` | False | False | **True** | WRONG |
| `2 ** 53 + 1 != 9007199254740992.0` | True | True | **False** | WRONG |
| `2 ** 53 + 1 < 9007199254740992.0` | False | False | False | ok (coincidence: both round to equal) |
| `2 ** 53 + 1 > 9007199254740992.0` | True | True | **False** | WRONG |

Every WRONG row exits 0. The engines DISAGREE with each other here (the
interpreter is pure Python and exact), so this is also a
test_runtime_diff-class divergence, not only a CPython one.

The threshold is 2**53: ints up to it are exactly representable, so
`2**53 > 9007199254740991.99`-class shapes are fine; past it the spacing
of doubles is >= 2 and the promotion erases the low bits.

## Root cause

Three sites, one mechanism — the int operand promotes to `double` before
comparing:

1. The comparison tail's generic `_binop_into` (native C `>`/`==` on an
   int64 and a double promotes the int to double — C's own rule).
2. `mojo_cmp_word`'s 'd' arm and `mojo_cmp_ord`'s 'd' arm (both convert
   the plain-int side with `(double)mojo_box_int(...)` — deliberately
   "native double semantics", the parity the cmp-order landing kept).
3. The min/max float fold (`_lnc_min_max_strings_arm`'s double arm) —
   same promotion, now fixed (the fold routes through `mojo_cmp_ord` with
   boxed operands when any argument may be a box).

CPython compares an int and a float EXACTLY (never rounding the int to a
double first): its richcompare converts the float to an exact rational
(mantissa * 2**e) and compares in that domain.

## Fix plan

The exact mechanism already exists: `_bi_cmp_double` (fire_runtime.c, the
cmp-order landing) compares a bigint against a double's exact
mantissa*2**e. Extend it into CPython's own two-tier algorithm:

1. A helper (or an extension of `mojo_cmp_ord`'s arms) for int-vs-float:
   fast path — promote both to double; if the answers DIFFER, the double
   answer is final (promotion is monotone: different doubles => different
   exact values order the same). If they compare EQUAL but either int is
   outside +-2**53, take the slow path — bigint-ify the int
   (`_bi_of_word`) and run `_bi_cmp_double`. That is CPython's trick, and
   it keeps the fast path one call for the common small-int shapes.
2. Route the three sites above through it: the tail's int-vs-float
   comparison pairs (static types: is_int_word beside is_double — the
   gate shape, no may-be-box needed), the helpers' 'd' arms' plain-int
   side, and the min/max float fold (with its winner-as-itself return
   fix, owned by that doc).
3. `==`/`!=` ride the same exactness (`mojo_box_eq`'s int-vs-double arm
   has the same promotion — measure before assuming).

## Tests that prove the fix

- The measured table as a pydiff corpus row (compiled vs CPython) + a
  test_runtime_diff three-engine row (the interpreter is already right —
  the row fails until the compiled path lands).
- Exactness at the boundary: `2**53` vs float(2**53) (equal, both
  representable), `2**53 + 1` vs float(2**53) (greater — the measured
  row), `-(2**53 + 1)` vs float(-2**53) (less), and a big-int side
  (`2**100 == 1e100`-class shapes — the bigints' own exactness already
  lands in `_bi_cmp_double`; the float literal's own value is whatever
  CPython's parser rounds it to, which both engines must share).
- The fast path stays one call: no pydiff/runtime-diff row may regress on
  the small-int float shapes flow/23 already pins (`1 < 1.5`, `2 > 1.9999`).