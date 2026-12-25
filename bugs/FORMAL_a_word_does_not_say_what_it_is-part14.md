# FORMAL: a raise message with a formatted untyped library parameter prints an address (part 14)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

An untyped parameter of a library function used in a formatted message of a
`raise`, `def boom(s): raise ValueError(f"bad {s}")` called as `boom("x")`,
prints `ValueError: bad 4375137123` on stderr where CPython's last line is
`ValueError: bad x`. The function cannot be copied into the caller (a
`RaiseStmt` is not in `_COPIED_STMTS`) and `formal/last_words.py` formats the
untyped parameter as a number. The program must end with status 1 and the last
line `ValueError: bad x` on both architectures.

## Acceptance

- The library program exits 1 with stdout empty and last stderr line
  `ValueError: bad x`.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part14 -- python3 test_formal_word_said.py raise_library_parameter_format

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints
`stderr ['ValueError: bad 4308568931']; want CPython's stderr ['ValueError: bad x']`.
