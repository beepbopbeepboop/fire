# FORMAL: a decorated library function reads a string parameter as a number (part 5)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A library function handed a string for an undeclared parameter is copied into
the caller (`formal/true_division.py::bring_texts_in`), but `_needs` returns
`None` when `fn.decorators` is non-empty. A decorated function,
`@tag` on `def use(s): return s + "!"`, is therefore not copied, `s` stays a
word, and the `+` adds two addresses instead of printing `x!`. A decorator that
is a plain function returning its argument (and the decorator's own definition)
must be carried with the copied function, or the parameter's text kind
otherwise made known.

## Acceptance

- A decorated library function builds and `print(use("x"))` prints `x!` on both
  architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part5 -- python3 test_formal_word_said.py library_text_decorator

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints an address as a
number (`printed '4353446688' ...; want CPython's 'x!'`).
