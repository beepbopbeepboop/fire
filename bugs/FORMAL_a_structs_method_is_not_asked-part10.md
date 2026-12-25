# FORMAL: a copied library function may use a module dict with a tuple key (part 10)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A library function that uses a module dict holding a key that is neither an
integer literal nor a string literal (`D = {"a": 1, (1, 2): 3}`), called with a
caller's struct whose `__bool__` is not one `truth_only._only_reads` finds
early (it loops, divides by a non-literal, indexes, or prints), must still be
copied for the struct and ask its method. Today the program is refused by name
(`ask` is compiled without knowing the type of its parameter `x`); the copy
cannot carry the dict (see `formal/module_variables.py::replace`/`note_room`,
`formal/paths.py`'s copies, `formal/truth_only.py::_only_reads`).

## Acceptance

- With a looping `__bool__`, `print(ask(R(9)), ask(R(1)))` prints `1 0` as
  CPython does, and the program builds on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part10 -- python3 test_formal_structs_asked.py copied_dict_tuple_key

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today both
architectures refuse the build (`ask` is compiled without knowing the type of
its parameter `x`).
