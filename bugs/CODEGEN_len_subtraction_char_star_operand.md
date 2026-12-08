# CODEGEN: integer subtraction with a `char *` operand (local type confusion)

Filed 2026-12-03 from the `fire.py` whole-closure build. The runtime
manifestation is fixed (2026-12-08); the filed compile-error site no longer
occurs — see Resolution.

## Symptom

```
mojo/backend_gimple/emit_calls.py:849:14: error: invalid operands to binary - (have 'int64_t' and 'char *')
  849 |         _expect = _n - _p - _s
```

## Observations

- The Python source is `_expect = _n - _p - _s` where `_n`, `_p`, `_s` are ints (they index and
  count arguments: `_n` is the positional count, `_p` the number of fixed parameters, `_s` the
  number of star-args). Only `_p` came out as `char *` in the generated C.
- Likely cause: a local name `_p` is also bound to a string elsewhere in the same function, and the
  compiled path's type for the name is a single per-function slot (no per-binding typing). Not
  verified. Check other `_p` bindings in `emit_calls.py` around line 800-850.

## Quick test (to add)

A function that binds `p` to an int in one branch and to a `str` in another, then computes
`n - p - s` after the join. Assert the generated C does not subtract a `char *`.

## Status

### 2026-12-03: filed, not reproduced. Next step: reproduce the rebinding shape above.

### 2026-12-03: confirmed by the typed-IR checker (the cause is a reassigned local)

The closure contains `_t242 = _n - _p;` (`emit_calls.py:849`), and `_p` is assigned
`(char *)` elsewhere in the same function, so its type at the subtraction is `char *`. The checker
now reports this as `op-ptr-illegal` ("integer minus pointer (int64_t - char *)"). The fix belongs in
the emitter: a local that holds two C types must not share one name.

### 2026-12-08: the filed compile-error site no longer occurs; the reproducible runtime bug is fixed

The filed `_expect = _n - _p - _s` is no longer emitted as C arithmetic on a name that could be a
user string. `emit_calls.py` now computes the expected count in Python (`_expect = _n - _p - _s`,
line 870, all `len()` ints) and emits it as a literal (`_exp_v = gen._new_val('int64_t', str(_expect))`),
so there is no C `int64_t - char *` at that site any more. Verified with a splat call whose locals
`_n/_p/_s` are rebound to strings: it compiles and runs.

The reproducible bug was one layer down and is the same "local holds two types" confusion, at the
RUNTIME level in the word arithmetic helpers: a local rebound from `int` to `str` keeps one word
slot, and `mojo_sub_words` / `mojo_add_words` / `mojo_floordiv_word` / `mojo_mod_word` fell through
to the plain-integer path, where `mojo_box_int` answers a **string** box with its **char pointer**
(`fire_runtime.c` kind `'p'` → `bx->bits`). So `n - p` for `p` rebound to `"x"` computed on the
pointer's value and printed an address difference (or a bogus quotient/remainder) instead of raising.
`mojo_box_int` on a str is the `char *` operand the filed title is about — it just leaked into the
generated arithmetic instead of the generated C.

Fix: the four word helpers now dispatch on operand kind FIRST. A text operand beside a non-text
operand raises CPython's TypeError via `_mojo_arith_type_error_msg`, which names each operand by its
kind (a plain word is `int`, a box takes its kind's Python name, so `0 - "x"` reads `'int'` and
`'str'`, not `'NoneType'`). This covers `-`, `+`, `//`, `%` (and `+`'s mixed str/int). The check is
first in `mojo_sub_words` so it beats the `'I'`/`'d'` arms too (a string beside a bignum or float is
a TypeError, not a limb/double operation). Legitimate behaviour is untouched: `str + str`
concatenates, `int * str` / `str * int` repeat, `str // str` and `str % str` now correctly raise
where they previously read garbage.

Regression: `test_runtime_diff.py` gains a CPython-comparable case `str_rebound_arith` (all three
engines — interpreter, JIT, CPython — print `TypeError` for the three caught ops and the correct
values for the legitimate neighbours: `10*3`, `10//3`, `10%3`, `10/4`, `"ab"+"cd"`, `"ab"*3`,
`3*"ab"`, and `2**100` `-/+//%`). Passes 1/1. The 24-case
`test_regress_int64_native_arith.py` suite is still 24/24 with the change.

### Resolution

Root cause: a word arithmetic helper treated a string box as if it were the integer it was
coerced to, reading its char pointer as the value. Fixed by kind dispatch with a CPython-matching
TypeError in `mojo_sub_words` / `mojo_add_words` / `mojo_floordiv_word` / `mojo_mod_word`
(`runtime/fire_runtime.c`). The emitter-side name-collision the 2026-12-03 checker flagged no
longer produces C arithmetic on the colliding name (the count is computed in Python and emitted as a
literal). Both the filed compile-error site and the reproducible runtime bug are addressed.
