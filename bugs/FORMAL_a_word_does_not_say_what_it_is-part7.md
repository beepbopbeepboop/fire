# FORMAL: `from m import *` brings no declarations in (part 7)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

`from lib import *` brings no declarations in, because
`formal/imports.py::imported_function_defs` reads the names an import spells
(`_from_import_bindings` yields `*`, not the library's names). With a library
function `def back(s): return s`, an explicit import lets `_handed_back` tell
that the answer is the argument passed, so `back("x")` prints `x`; the star
import leaves the answer unknown and the program prints an address, `1` for
`True` and `0` for `None` for `print(back("x"), back(3), back(True),
back(None))`. The star import must resolve the library's function declarations
the same way a named import does, so that call prints `x 3 True None`.

## Acceptance

- A program with `from lib import *`, `def back(s): return s` in `lib.py`, and
  `print(back("x"), back(3), back(True), back(None))` prints `x 3 True None`
  on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part7 -- python3 test_formal_word_said.py library_star_import

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints an address, `1`
and `0` (`printed '4332211208 3 1 0' ...; want CPython's 'x 3 True None'`).
