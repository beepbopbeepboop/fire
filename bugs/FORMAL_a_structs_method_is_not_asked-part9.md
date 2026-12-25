# FORMAL: a list grown through a second name asks its elements' methods (part 9)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A list reached through a second name and grown through it (`xs = [1]; ys = xs;
ys.append(R(1))`) must have room for the append and ask `R.__bool__` when its
elements are tested: `print([1 if x else 0 for x in xs])` is `[1, 0]`. Today
the typed build refuses `list.append()` because the receiver is not a list
literal it appends to (see `formal/paths.py`'s alias/list binding and
`formal/list_methods.py`).

## Acceptance

- The aliased-list program builds and prints `[1, 0]` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part9 -- python3 test_formal_structs_asked.py list_alias_object

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today both
architectures refuse the build because `list.append()` is not lowered for that
receiver.
