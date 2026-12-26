# FORMAL: an exception returned by a call writes no last line (part 19)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A `raise` of the value returned by a call, `class E(Exception): pass; def
make(): return E("boom"); def f(): raise make()`, builds and exits 1 but writes
nothing on stderr. `formal/last_words.py::_line_of` sees a `CallExpr` whose
function is the name `make` and reads `make` as the exception's class
(`_base_of("make", structs)`), but `make` is a function, not a class in
`structs` or `builtins`, so it returns `None`. CPython's last line is `E:
boom`; the program must write it and exit 1.

## Acceptance

- The program exits 1 with empty stdout and last stderr line `E: boom` on both
  architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part19 -- python3 test_formal_word_said.py raise_exception_by_call

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints
`printed '', exit 1, stderr []; want CPython's '', exit 1, stderr ['E: boom']`.
