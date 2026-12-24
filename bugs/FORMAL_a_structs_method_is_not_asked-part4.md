# FORMAL: starred unpacking binds the struct and the rest list (part 4)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

`x, *rest = many()` where `many()` returns a list of structs must bind `x` to
the first struct (so `if x:` asks `R.__bool__`) and `rest` to the remaining
list (so `len(rest)` is 2). Today the typed build refuses with `'rest' has no
home` rather than binding the starred target.

## Acceptance

- The program `x, *rest = many()` with `many()` returning
  `[R(1), R(9), R(2)]` prints `0 2` and exits 0 on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part4 -- python3 test_formal_structs_asked.py unpack_starred

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today both
architectures refuse the build with `'rest' has no home`.
