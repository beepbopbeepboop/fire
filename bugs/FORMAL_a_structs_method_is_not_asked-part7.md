# FORMAL: a field holding a one-field struct or a number asks its method (part 7)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A field that holds a one-field struct first (`h = H(R(1))`, so `h.r` is `R`)
and a number later (`h.r = 7`) must ask `R.__bool__` at the first truth test
and read the number at the second. Today both tests answer from the word and
print `1` then `1` where CPython prints `0` then `1` (see
`formal/operators.py`'s field/attribute tracking and `formal/paths.py`).

## Acceptance

- `print(1 if h.r else 0)` before and after `h.r = 7` prints `0` then `1` on
  both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part7 -- python3 test_formal_structs_asked.py field_struct_or_number

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today it
fails with `printed '1\n1' ... want CPython's '0\n1'`.
