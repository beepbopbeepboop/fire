# FORMAL: an object a library keeps in a module variable keeps its methods (part 5)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

`keep(Q(1))` where `keep(x)` stores its undeclared parameter in the library's
module variable `LAST`, and `kept()` asks `if LAST`, must ask `Q.__bool__` when
called. Today the library is compiled without seeing `Q` and answers from the
word, printing `1` where CPython prints `0`. The module variable the library
keeps in must carry the struct/its truth method to the ask (see
`formal/module_variables.py`, `formal/paths.py`, `formal/truth_only.py`).

## Acceptance

- `keep(Q(1)); print(kept())` with `Q.__bool__` returning `self.n > 3` prints
  `0` and exits 0 on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part5 -- python3 test_formal_structs_asked.py library_keeps_object

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today it
fails with `printed '1' ... want CPython's '0'`.
