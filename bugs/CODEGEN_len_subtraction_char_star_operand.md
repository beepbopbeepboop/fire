# CODEGEN: integer subtraction with a `char *` operand (local type confusion)

Filed 2026-12-03 from the `fire.py` whole-closure build. Not reproduced yet.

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
