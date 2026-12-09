# Runtime-raised TypeError: `str(e)` carries the class name

**Status:** open (filed 2026-12-09 while landing the maybe-none `+` guard
(f0f7ed411: a maybe-none list slot added silently instead of raising
TypeError), now fixed).

## What

`_mojo_type_error_set` (runtime/fire_runtime.c, around line 3666) stores the
message as `"TypeError: <detail>"`. That is the uncaught-traceback form, and
it is what `Unhandled exception: TypeError: ...` shows. But the same stored
string is the exception's `str(e)`, so a program that catches the error and
prints `e` sees the class name twice in the shape CPython never produces.
Compiled `raise TypeError("x")` stores the bare text, so the two producers
disagree.

## Measured (2026-12-09, after the maybe-none `+` fix)

    def main():
        vals = [9007199254740993, 9007199254740992.0, None]
        try:
            print(vals[2] + 1)
        except TypeError as e:
            print(e)
    main()

compiled with `python3 fire.py build`: `TypeError: unsupported operand type(s) for +: 'NoneType' and 'int'`

CPython 3: `unsupported operand type(s) for +: 'NoneType' and 'int'`

The control, `raise TypeError("plain message")` caught and printed, gives
`plain message` (correct).

## Expected

`str(e)` for a runtime-raised TypeError is the bare detail, as for a compiled
`raise`. The uncaught form keeps its `TypeError: ` prefix, which tests parse
from stderr (`test_container_ordering.py`, `test_dict_tuple_key.py`), so the
prefix must move to the uncaught printer, not disappear.

## Next step

1. Store the bare detail in `_mojo_type_error_set` (and `mojo_raise_type_error`'s
   callers) and make the uncaught printer (`mojo_raise`, "Unhandled exception:")
   prepend the class name from the exception tag (`_MOJO_EXC_TAG_TYPEERROR`).
   Check the other raisers (`mojo_raise_zero_division`, which has the same
   prefixed shape) in the same change.
2. Pin it: a case in `test_regress_int64_native_arith.py` that prints `str(e)`
   and expects the bare CPython wording (the `maybe_none_slot_add_raises` case
   currently checks with `in` precisely because this is open), plus the
   uncaught stderr form in the existing `test_container_ordering.py` parsers.

Related: the ordering wording for a None operand was a separate message-text
question -- `<`/`<=`/`>`/`>=` on a None operand answered the arithmetic text
("unsupported operand type(s) for <: ..."); it is fixed: the None guard now
spells the ordering comparisons in CPython's comparison wording. What remains
of it here is only the prefix, which is this doc's subject.
