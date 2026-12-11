# Ordering a list of `None`s names `int` in the TypeError

Found while running `test_container_ordering.py` as the regression check for the keyed-`sorted`
operand-free change (`test_sorted_frees_fresh_operand.py`). Pre-existing: reproduces identically
on the code before that change, so it is not caused by it.

## Symptom

`python3 test_container_ordering.py` on HEAD: `PASS=48 FAIL=2 of 50`.

```
FAIL   refuse-none-lt-none          the TypeError text differs
  cpython:   TypeError: '<' not supported between instances of 'NoneType' and 'NoneType'
  compiled: TypeError: '<' not supported between instances of 'NoneType' and 'int'
FAIL   refuse-none-gt-none          the TypeError text differs
  cpython:   TypeError: '>' not supported between instances of 'NoneType' and 'NoneType'
  compiled: TypeError: '>' not supported between instances of 'NoneType' and 'int'
```

The refusal itself is right (both sides refuse, exit as TypeError). Only the operand type named in the
message is wrong: the compiled path reports the second operand as `int`, because a `None` element of a
list is held as the int64 word 0 (the None sentinel), so its recorded element type is `int64_t`.

## Expected

The message names `NoneType` for both operands, as CPython does.

## Next step

Find where the refusal text for `<` / `>` between elements is built (grep the `not supported between
instances of` string in `mojo/backend_gimple/`), and make the type name come from the operand's
static None-ness, not from its slot type, for an element whose recorded type is the None sentinel.
Quick test: `python3 test_container_ordering.py` (the two `refuse-none-*` cases must pass; the other
48 must stay green).
