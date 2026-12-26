# FORMAL: names unpacked from a list keep their struct's methods (part 21)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

`x, y = [R(1), R(9)]` — a name unpacked from a list display, from a call
answering one, or from a nested group over one — must bind each name to the
element the list answers, so `if x:` asks `R.__bool__`. The typed build reads
an unpacked name's type out of the value (`Scope._held`'s `("split", ...)`
binding in `formal/operators.py`): the walk takes a position out of a `Tuple`
only, and a list's type is an `Items` join with no positions of its own, so
every name unpacked from a list falls back to the word — the program prints
`1 1 1 1 1 1 0` where CPython prints `0 1 0 1 0 1 0`. (A name unpacked from a
tuple display, from a call answering one, or from a name holding one keeps its
struct's method: the element types are read from the value, part2 landed
2026-12-25.)

The exact next step: in the `("split", ...)` branch of `Scope._held`, where
the path walk requires `isinstance(held, Tuple)`, read `held.item` when `held`
is an `Items` and the path continues through it — the element a list answers
at any position is its `Items.item`, which is what `of`'s `SubscriptExpr`
branch already answers for `x = lst[0]` and for the lowered starred unpack
(`tmp = value; x = tmp[0]`, 9e77d2989). A nested group over a list then reads
its inner positions the same way.

## Acceptance

- `test_formal_structs_asked.py unpack_from_a_list` prints CPython's
  `0 1 0 1 0 1 0` on both architectures: a flat unpack of a list display
  (`x, y = [R(1), R(9)]`), of a call answering one (`a, b = pair()`), and of
  a nested group over one (`(c, d), e = ([R(1), R(9)], R(2))`).
- The tuple forms stay green: `unpack_returned_tuple`, `unpack_nested_tuple`,
  `unpack_nested_tuple_without_bool`, `unpack_starred_tuple_middle`.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part21 -- python3 test_formal_structs_asked.py unpack_from_a_list

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today it
fails with `printed '1 1 1 1 1 1 0' ... want CPython's '0 1 0 1 0 1 0'`.