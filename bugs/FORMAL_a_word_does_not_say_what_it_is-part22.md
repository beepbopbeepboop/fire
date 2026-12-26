# FORMAL: an f-string value with a float field is refused (part 22)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

An f-string that is a value and has a field that is a float, `x = 1.5; s =
f"{x}"; print(s)`, is refused by the build ("... `len(str(n))` with n = 10 ...
`strlen` walking the bytes at address 10 ... building the text with `+` is the
same missing buffer refused under another name"). `print` writes a float
itself (its helper), but a composed string value has no buffer to write it to;
`formal/text_values.py::compose` is where a function that composes them would
be called. The program must build, run and print CPython's `1.5` on both
architectures.

## Acceptance

- `x = 1.5; s = f"{x}"; print(s)` builds and prints `1.5` on both
  architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part22 -- python3 test_formal_word_said.py fstring_float_field_value

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today both architectures fail
with `did not build: ...; want CPython's '1.5\n' []`.
