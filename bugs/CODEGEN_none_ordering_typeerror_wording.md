# None in an ordering comparison raises the arithmetic TypeError wording

**Status:** open (filed 2026-12-09 by the LAND decision on `work/fix-gate-int64-native-arith`).
The exception TYPE is right on master; only the message text is wrong.

## What

`mojo_none_arith_guard` (runtime/fire_runtime.c, around line 3650) builds its
message as `unsupported operand type(s) for <op>: 'NoneType' and '<other>'`.
That is the arithmetic wording. CPython's ordering wording is
`'<' not supported between instances of 'NoneType' and 'int'`.

Ordering comparisons with a possibly-None operand reach this guard through
`_tagged_cmp_select` and the exact ordering arm of `_lower_binary_tail`
(`mojo/backend_gimple/emit_exprs.py`, the maybe-none branch near line 7939),
both of which call `_none_arith_guard(gen, op, ...)` with the comparison
operator.

## Measured (2026-12-09, master 68f047d7f)

    def main():
        vals = [9007199254740993, 9007199254740992.0, None]
        try:
            print(vals[2] < 1)
        except TypeError as e:
            print(e)
    main()

compiled with `python3 fire.py build` and run:

    TypeError: unsupported operand type(s) for <: 'NoneType' and 'int'

CPython 3 for the same comparison (`vals[2] < 1`):

    TypeError: '<' not supported between instances of 'NoneType' and 'int'

## Expected

`None < 1` raises TypeError with CPython's comparison message.

## Next step

1. Add a comparison-wording path to the guard: either a
   `mojo_none_cmp_check` in runtime/fire_runtime.c, or an op-class argument to
   `mojo_none_arith_guard` that selects `'<' not supported between instances
   of ...` for `< <= > >=` (and `==`/`!=` never reach the guard).
2. Route the two ordering callers in emit_exprs.py through it.
3. Pin the message text, not just the type. The existing
   `maybe_none_slot_ordering` case in test_regress_int64_native_arith.py only
   catches `TypeError` and prints the literal `'TypeError'`, so it cannot see
   this. Change that case (or add one) to print `str(e)` and pin CPython's
   wording.

Related: the maybe-none `+` miscompile (`None + 1` on a list slot answered 1)
is fixed: `_tagged_arith_select` now guards maybe-none words, so the arithmetic
arm reaches `mojo_none_arith_guard`. The ordering wording here is the remaining
question.
