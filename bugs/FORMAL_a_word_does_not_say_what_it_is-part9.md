# FORMAL: a function that answers True or an int prints 1 for True (part 9)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A function that answers `True` for one call and an int for another,
`def f(b): return True if b else 3`, prints `1` for `True` (`print(f(1),
f(0))` gives `1 3` where CPython gives `True 3`). A bool is the word 0 or 1 and
an int shares the word, so the printed kind is lost. A stop here would lose the
programs that print a right number, so the fix must keep both answers right:
the boolean answer must print `True` and the integer answer `3`.

## Acceptance

- `print(f(1), f(0))` prints `True 3` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part9 -- python3 test_formal_word_said.py bool_or_int

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints
`printed '1 3' ...; want CPython's 'True 3'`.
