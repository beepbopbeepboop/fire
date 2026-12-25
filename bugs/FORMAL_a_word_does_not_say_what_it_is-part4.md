# FORMAL: a library function with a try reads a string parameter as a number (part 4)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A library function handed a string for an undeclared parameter is copied into
the caller (`formal/true_division.py::bring_texts_in`), but `_needs` rejects
every statement outside `_COPIED_STMTS`, which does not include `TryStmt`. A
function with a `try`, `def use(s): try: return s + "!" except ValueError:
return s`, is therefore not copied, `s` stays a word, and the `+` adds two
addresses instead of printing `x!`. The `try` must be copyable (or the
parameter's text kind otherwise made known).

## Acceptance

- A library function with a `try` builds and `print(use("x"))` prints `x!` on
  both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part4 -- python3 test_formal_word_said.py library_text_try

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints an address as a
number (`printed '4318565152' ...; want CPython's 'x!'`).
