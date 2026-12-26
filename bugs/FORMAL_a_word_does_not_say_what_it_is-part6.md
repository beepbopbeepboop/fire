# FORMAL: a library method reads a string parameter as a number (part 6)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A library method handed a string for an undeclared parameter still reads the
word as a number. `formal/true_division.py::_strings_given`/`_bring_in` skip
methods (`_abi_of(fn).is_method(fn)`), so `class Box: def use(self, s): return
s + "!"` is never copied or told that `s` is text; `b.use("x")` adds two
addresses instead of printing `x!`. Methods must get the same string-parameter
treatment as free library functions (or a refusal instead of a wrong number).

## Acceptance

- A library class method handed `"x"` prints `x!` on both architectures:
  `print(b.use("x"))` where `b = Box()`.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part6 -- python3 test_formal_word_said.py library_text_method

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints an address as a
number (`printed '4373025568' ...; want CPython's 'x!'`).
