# FORMAL: a stored 0 from a conditional None is read as None (part 11)

Split from `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md` (hard — no slot:
opus).

## Goal

`v = d[k] if k in d else None` followed by `if v is None:` treats a stored `0`
as `None`: None is the word 0, so `d = {1: 0}; def f(k): v = d[k] if k in d
else None; if v is None: return 1; return 0` prints `1 1` for `print(f(1),
f(2))`, where CPython prints `0 1` (the stored 0 is not None; the absent key is
None). The conditional's None sentinel must be told from a stored integer 0
(see `formal/optional_cells.py` / `formal/true_division.py`).

## Acceptance

- `print(f(1), f(2))` prints `0 1` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label said-part11 -- python3 test_formal_word_said.py stored_zero_is_none

`test_formal_word_said.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout, exit
status and the last line of stderr against CPython. It ends
`formal word said: PASS=2 FAIL=0` and exits 0; today it prints
`printed '1 1' ...; want CPython's '0 1'`.
