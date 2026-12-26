# FORMAL: a raise message with a formatted field of an object writes no last line (part 13)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A field of an object inside a formatted message in a `raise`,
`class C: def __init__(self, n): self.n = n; def f(): c = C("boom"); raise
ValueError(f"bad {c.n}")`, builds and exits 1 with stdout `1` but writes
nothing on stderr. `formal/last_words.py::_line_of`/`_words` cannot make the
text for an object's field in a formatted raise message. CPython's last line
of stderr is `ValueError: bad boom`; the program must end with status 1 and
write that line.

## Acceptance

- The program prints `1`, exits 1, and its last stderr line is
  `ValueError: bad boom` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part13 -- python3 test_formal_word_said.py raise_object_field_format

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints
`printed '1', exit 1, stderr []; want CPython's '1', exit 1, stderr ['ValueError: bad boom']`.
