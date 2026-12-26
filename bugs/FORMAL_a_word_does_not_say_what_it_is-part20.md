# FORMAL: an f-string value with a conversion is refused (part 20)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

An f-string that is a value and has a conversion, `x = "ab"; s = f"{x!r}";
print(s)`, is refused by the build ("... building the text with `+` is the same
missing buffer refused under another name"). `formal/text_values.py::compose`
only turns plain interpolated literals into `"a" + str(x)`, and leaves one with
a conversion to the refusal; this is where a function that composes them would
be called. The program must build, run and print CPython's `'ab'` (the repr of
the string, with quotes) on both architectures.

## Acceptance

- `x = "ab"; s = f"{x!r}"; print(s)` builds and prints `'ab'` on both
  architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part20 -- python3 test_formal_word_said.py fstring_conversion_value

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today both architectures fail
with `did not build: ...; want CPython's "'ab'\n" []`.
