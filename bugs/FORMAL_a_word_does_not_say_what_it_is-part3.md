# FORMAL: a library function with an inner function reads a string parameter as a number (part 3)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A library function handed a string for an undeclared parameter is copied into
the caller (`formal/true_division.py::bring_texts_in`), but `_needs` returns
`None` for any nested `FunctionDef`/`LambdaExpr`. A function with an inner
function, `def use(s): def inner(): return "z"; return s + inner()`, is
therefore not copied, `s` stays a word, and the `+` adds two addresses instead
of printing `xz`. The inner function must be copied with its outer one (or the
parameter's text kind otherwise made known).

## Acceptance

- A library function with an inner function builds and `print(use("x"))`
  prints `xz` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part3 -- python3 test_formal_word_said.py library_text_inner_function

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints an address as a
number (`printed '4349006624' ...; want CPython's 'xz'`).
