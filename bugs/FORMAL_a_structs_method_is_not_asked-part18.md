# FORMAL: a library's dict .pop and .setdefault (part 18)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A library function receiving a dict (`d`) and a key (`k`) with no declared
types must lower `d.pop(k, 0)` and `d.setdefault(k, 5)` with string-key text
comparison, rather than refusing the method call on a value receiver. Today the
backend refuses `pop` and `setdefault` as methods it does not lower (see the
dict method lowering in the arm64/x86_64 backends and `formal/key_text.py`).

## Acceptance

- `print(go({"ab": 1}, "ab"), go({"ab": 1}, "zq"))` prints `15 5` and exits 0 on
  both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part18 -- python3 test_formal_structs_asked.py dict_pop_setdefault

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today both
architectures refuse the build at `d.pop()`.
