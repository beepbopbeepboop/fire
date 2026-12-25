# FORMAL: a name holding a one-field struct or a number asks its method (part 6)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A name that holds a one-field struct on one path (`v = R(1)`) and a number on
another (`v = 5`) must answer `if v:` by calling `R.__bool__` for the struct and
the word's truth for the number. Today the typed build treats `v` as a word and
prints `1 1` where CPython prints `0 1` (`formal/operators.py` /
`formal/paths.py`'s kind following).

## Acceptance

- `def f(k): if k: v = R(1) else: v = 5; return 1 if v else 0` with
  `print(f(True), f(False))` prints `0 1` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part6 -- python3 test_formal_structs_asked.py name_struct_or_number

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today it
fails with `printed '1 1' ... want CPython's '0 1'`.
