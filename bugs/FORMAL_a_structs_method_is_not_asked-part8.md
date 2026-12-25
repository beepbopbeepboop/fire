# FORMAL: a list grown with += asks its elements' methods (part 8)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A list built with a number and grown with `+=` by a struct (`xs = [1];
xs += [R(1)]`) must ask `R.__bool__` when its elements are tested:
`print([1 if x else 0 for x in xs])` is `[1, 0]`. Today it prints `[1, 1]`
because the `+=` growth is not followed as a change of the element kind (see
`formal/list_methods.py`, `formal/paths.py`'s list handling and
`formal/operators.py`'s `Items`).

## Acceptance

- `xs = [1]; xs += [R(1)]; print([1 if x else 0 for x in xs])` prints
  `[1, 0]` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part8 -- python3 test_formal_structs_asked.py list_iadd_object

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today it
fails with `printed '[1, 1]' ... want CPython's '[1, 0]'`.
