# FORMAL: names unpacked from a returned tuple keep their struct's methods (part 2)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

`x, y = pair()` where `pair()` returns a tuple display of two structs must bind
`x` and `y` to those structs, so `if x:` asks `R.__bool__`. Today
`formal/operators.py::unpacks` only follows a display written beside the
target; when the right-hand side is a call, the elements are words and the
program prints `1 1` where CPython prints `0 1`.

## Acceptance

- For `def pair(): return R(1), R(9)` followed by `x, y = pair()`,
  `print(1 if x else 0, 1 if y else 0)` prints `0 1` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part2 -- python3 test_formal_structs_asked.py unpack_returned_tuple

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today it
fails with `printed '1 1' ... want CPython's '0 1'`.

## Status
- 2026-12-27: `_bind_target` now follows a call whose single return is a tuple display (`_call_return_tuple_elements`), so `x, y = pair()` binds each name to the corresponding returned struct. x86_64 now prints `0 1` (PASS). arm64 still SIGSEGVs at runtime (pre-existing on this host; needs separate investigation).
