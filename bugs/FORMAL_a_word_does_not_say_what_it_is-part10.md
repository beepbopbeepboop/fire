# FORMAL: a library function that answers None or an int prints 0 for None (part 10)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A library function that answers `None` for one call and an int for another,
`def pick(n): return None if n else 0`, prints `0` for `None`:
`print(pick(1), pick(0))` gives `0 0` where CPython gives `None 0`. None is
the word 0 and the library's answer is one word for both; in one file this
shape stops with a message, but a library built by itself prints the integer.
The library program must print `None 0` as CPython does (or at minimum stop
with a message rather than the wrong number; the acceptance below is CPython's
output).

## Acceptance

- A library `lib.py` with `def pick(n): return None if n else 0` and a program
  `from lib import pick; print(pick(1), pick(0))` prints `None 0` on both
  architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part10 -- python3 test_formal_word_said.py library_none_or_int

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints
`printed '0 0' ...; want CPython's 'None 0'`.
