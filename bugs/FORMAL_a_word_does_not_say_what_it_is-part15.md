# FORMAL: a container in a raise message writes no last line (part 15)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A container in the message of a `raise`, `raise ValueError([1, 2])`, builds
and exits 1 with stdout `1` but writes nothing on stderr.
`formal/last_words.py::_words` asks `_print_fragments` for the value and gets a
`CodegenError` ("more than one call writes it") for a container, so no last
line is emitted. CPython's last line is `ValueError: [1, 2]`; the program must
write that line on stderr and exit 1.

## Acceptance

- The program prints `1`, exits 1, and its last stderr line is
  `ValueError: [1, 2]` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part15 -- python3 test_formal_word_said.py raise_message_container

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints
`printed '1', exit 1, stderr []; want CPython's '1', exit 1, stderr ['ValueError: [1, 2]']`.
