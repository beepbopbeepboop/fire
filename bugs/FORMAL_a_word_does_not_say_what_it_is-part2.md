# FORMAL: a library function reading a module variable reads a string parameter as a number (part 2)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A library function handed a string for an undeclared parameter is copied into
the caller (`formal/true_division.py::bring_texts_in`) and is right there. One
that reads a variable of its module that is no number cannot be copied:
`_Source` keeps only `int`/`float` constants in `constants`, and `_needs`
names `WORDS` as a need, but `_copied` finds no declaration for an assignment
in `source.there`, so it returns `None`. Then `def use(s): return s + WORDS[0]`
with `WORDS = ["a"]` reads `s` as a word and adds two addresses. The fix must
let the function (and its module text) be brought in, so `use("x")` and
`use("y")` print `xa ya`.

## Acceptance

- A library with `WORDS = ["a"]` and `def use(s): return s + WORDS[0]` builds
  and `print(use("x"), use("y"))` prints `xa ya` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part2 -- python3 test_formal_word_said.py library_text_module_var

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints an address as a
number (`printed '4389753632 4389753648' ...; want CPython's 'xa ya'`).
