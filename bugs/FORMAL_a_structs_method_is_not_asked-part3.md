# FORMAL: nested tuple unpacking keeps its struct's methods (part 3)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A target nested inside a tuple display, `(a, b), c = three()` where `three()`
returns `(R(1), R(9)), R(2)`, must bind `a`, `b` and `c` to their structs and
ask `R.__bool__` at each truth test. Today the typed build either fails to bind
the inner names or crashes with exit 139 instead of printing CPython's
`0 1 0`.

## Acceptance

- The nested unpack program prints `0 1 0` and exits 0 on both architectures,
  with each truth test asking `R.__bool__`.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part3 -- python3 test_formal_structs_asked.py unpack_nested_tuple

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today both
architectures exit 139 with no output.
