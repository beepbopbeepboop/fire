# FORMAL: a library merges two dicts with | (part 17)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A library function that merges two dicts with `|` (`c = a | b`) must build the
merged dict with the right-hand value winning for a shared key and return its
length (or other value). Today the typed build classifies `c` as an `int` and
refuses `len(c)`, or treats `|` as a bitwise OR of blob addresses; it must lower
the dict merge with text-key comparison (see `formal/key_text.py` and the
dict/set operator lowering).

## Acceptance

- `print(merge({"ab": 1}, {"cd": 2}))` prints `2` and exits 0 on both
  architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part17 -- python3 test_formal_structs_asked.py dict_merge

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today both
architectures refuse the build (`len(c)` of a value classified as `int`).
