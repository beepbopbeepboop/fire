# FORMAL: a KeyError whose text needs an escape writes the wrong last line (part 16)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

A dict lookup whose missing key is a string that needs an escape, `d = {"x":
1}; print(d["x"]); print(d["a\nb"])`, must end with status 1 and CPython's last
line `KeyError: 'a\nb'` (the newline written as the two characters `\` and
`n`). Today the image stops in the place of the lookup with the long formal
diagnostic "`KeyError: 'a\\nb' is not a key of d. Python raises `KeyError` ...`"
because `formal/last_words.py::_say_key`/`_say_text` leaves out any text that
needs an escape. The program must write CPython's line as the last line of
stderr.

## Acceptance

- After printing `1`, the program exits 1 and its last stderr line is
  `KeyError: 'a\nb'` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part16 -- python3 test_formal_word_said.py raise_key_needs_escape

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints the long
"`KeyError: 'a\\nb' is not a key of d ...`" message where CPython's last line
is `KeyError: 'a\nb'`.
