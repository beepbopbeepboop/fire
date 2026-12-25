# FORMAL: a unit that names bytes anywhere keeps a character as an integer (part 12)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A unit that names `bytes` anywhere keeps a character of a string as an
integer, because the inference does not tell a `bytes` from a string. In
`def size(b): return len(b); def show(s): print(s[0]); print(size(b"hey"));
show("hey")`, the program prints `3` then `104` although `b"hey"` is a `bytes`
and `"hey"` is a string; CPython prints `3` then `h`. Naming `bytes` must not
turn the characters of every string in the unit into integers (see
`formal/text_items.py`, `formal/true_division.py`).

## Acceptance

- `print(size(b"hey"))` prints `3` and `show("hey")` prints `h` on both
  architectures (`3\nh`).

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part12 -- python3 test_formal_word_said.py bytes_named_in_unit

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints
`printed '3\n104' ...; want CPython's '3\nh'`.
