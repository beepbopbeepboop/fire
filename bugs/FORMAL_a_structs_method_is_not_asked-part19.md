# FORMAL: a library's dict .update (part 19)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A library function receiving a dict (`d`) with no declared type must lower
`d.update({"cd": 5})`, merging the given dict's text keys into `d`. Today the
backend refuses `update` as a method it does not lower on a value receiver
(see the dict method lowering in the arm64/x86_64 backends and
`formal/key_text.py`).

## Acceptance

- `go({"ab": 1})` with `def go(d): d.update({"cd": 5}); return len(d)` prints
  `2` and exits 0 on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part19 -- python3 test_formal_structs_asked.py dict_update

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today both
architectures refuse the build at `d.update()`.
