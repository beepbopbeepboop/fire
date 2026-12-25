# FORMAL: a library function answers a string for one call and a number for another (part 1)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A library function that answers a string for one call and a number for another,
`def pick(a, b): return a if b else 4`, must print CPython's answer for
`pick("x", 1)` and `pick("y", 0)`. `_Unit._foreign` and `_handed_back` in
`formal/true_division.py` only give a result when every answer is one kind for
the arguments of a call (a function returning only its parameters and
literals); here the returns are of two kinds, so the typed build refuses
`print(pick("x", 1), ...)` with "print() cannot tell whether CallExpr is a
string or a number ...". The values must say what they are (or be told per
call) so the output is `x 4`.

## Acceptance

- The library program builds and prints `x 4` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part1 -- python3 test_formal_word_said.py library_return_mixed

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today both architectures fail
with `did not build: error: print() cannot tell whether CallExpr is a string
or a number ...; want CPython's 'x 4\n' []`.
