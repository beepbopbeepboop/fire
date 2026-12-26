# FORMAL: `a == b` of parameters that are lists in one call and numbers in another (part 8)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

`def f(a, b): return a == b` called as `f([1], [1])` and `f(1, 1)`: the two
lists are compared by address, so `f([1], [1])` prints `False` where CPython
prints `True`. Called with lists alone it is right. The equality must compare
two lists by their elements when the parameters are lists, even though another
call passes numbers to the same function (`formal/true_division.py`'s kind
inference / `formal/operators.py`).

## Acceptance

- `print(f([1], [1]), f(1, 1))` prints `True True` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part8 -- python3 test_formal_word_said.py list_equality_kinds

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints
`printed 'False True' ...; want CPython's 'True True'`.
