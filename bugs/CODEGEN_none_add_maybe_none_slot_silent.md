# `None + 1` on a maybe-none list slot silently answers 1 (compiled path)

**Status:** open (filed 2026-12-09 by the LAND decision on `work/fix-gate-int64-native-arith`).
A silent wrong answer, not a crash: the compiled binary exits 0.

## What

A live-row slot read of a heterogeneous list (`vals[2]`, where the slot holds
`None`) is maybe-none. The comparison arms guard it with
`_none_arith_guard` (CPython's TypeError), but the arithmetic `+` path on the
same word does not raise: it treats the None box as 0.

## Repro (measured 2026-12-09, master 68f047d7f)

    def main():
        vals = [9007199254740993, 9007199254740992.0, None]
        try:
            print("add:", vals[2] + 1)
        except TypeError as e:
            print("add TypeError:", e)
        print("done")
    main()

`python3 fire.py build` then run:

    add: 1
    done

CPython 3 for the same expression:

    add TypeError: unsupported operand type(s) for +: 'NoneType' and 'int'

(Probe files lived in `.tmp/probe/`, not committed.)

## Expected

`vals[2] + 1` raises TypeError with CPython's arithmetic wording, the same
answer the comparison arms give.

## Next step

1. Dump the generated C for the repro (`python3 fire.py --dump <file>`) and
   find where `vals[2] + 1` lowers: confirm whether `_lower_binary_tail`'s
   arithmetic arm sees the word as maybe-none (`gen._word_is_maybe_none`) and
   skips `_none_arith_guard`, or whether the `+` routes through a
   `mojo_add_words` path that unboxes the None box to 0.
2. Make the arithmetic arm call `_none_arith_guard(gen, op, lv, ..., 1)` on a
   maybe-none word, mirroring the comparison arm near emit_exprs.py line 7939.
3. Pin it in test_regress_int64_native_arith.py with the repro above: expected
   output `add TypeError: unsupported operand type(s) for +: 'NoneType' and 'int'`
   followed by `done`. Run that file narrowly; it should fail before the fix.
