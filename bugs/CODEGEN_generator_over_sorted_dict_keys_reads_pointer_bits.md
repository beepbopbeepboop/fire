# CODEGEN: `list(p for p in sorted(d))` over a dict's keys prints string keys as pointer decimals

Found 2026-12-10 while running the covering file `test_gimple_runner.py` for the
`List[Double]` fix. The failing case is `gimple_generator_string_value_slot`
(test_gimple_runner.py, `test_generator_string_value_slot_over_inline_sorted`).

## Repro

    def main():
        texts = {"x": "1", "y": "2"}
        print(list(p for p in sorted(texts)))

    main()

Run through `test_gimple_runner.compile_mojo_to_gimple_exe`.

Actual: `[4322308320, 4322308352]` (pointer decimals of the key strings).
Expected: `['x', 'y']` (CPython prints the same).

## Not caused by the Double/Float change

Measured on a clean checkout of `HEAD` (before the `_TYPE_MAP` fix): the same
program prints `[4312175360, 4312175072]`. The fix that found it touches only
the `Double`/`Float` type spellings, which this program does not use.

## Next step

The generator expression's value slot is inferred from `sorted(<dict>)`. A
dict's iteration yields its KEYS, and the element record for those keys is
not carried through `sorted(...)`, so the value slot falls back to the int64
word and `list(...)` reads the string pointers as integers. The same test's
other three shapes (`sorted(["b","a"])`, `sorted(xs)` over a list) pass, so
the gap is specifically the dict-key source. Next: trace the element-type
answer for `sorted(d)` when `d` is a dict and make it answer `char *` (the
key type), then rerun `gimple_generator_string_value_slot`.
