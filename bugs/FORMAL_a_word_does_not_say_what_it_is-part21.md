# FORMAL: an f-string value with a format spec is refused (part 21)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

An f-string that is a value and has a format spec, `x = 7; s = f"{x:>4}";
print(s)`, is refused by the build ("... building the text with `+` is the same
missing buffer refused under another name"). `formal/text_values.py::compose`
leaves one with a format spec to the refusal; this is where a function that
composes formatted fields would be called. The program must build, run and
print CPython's `   7` (right-aligned in four columns) on both architectures.

## Acceptance

- `x = 7; s = f"{x:>4}"; print(s)` builds and prints `   7` on both
  architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part21 -- python3 test_formal_word_said.py fstring_format_spec_value

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today both architectures fail
with `did not build: ...; want CPython's '   7\n' []`.
