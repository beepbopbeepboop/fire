# FORMAL: adding a key to a module dict a copied function may replace (part 11)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A module dict `D` that a copied library function may replace with its own
literal (`global D; D = {...}` inside `ask(x)`) must still have room for a
spelled new key stored elsewhere (`D["new"] = 1` in `put()`). Today that store
is refused/stopped with a message saying the block is the copy's own and has no
room behind it; the program should build and print CPython's output (see
`formal/module_variables.py::replace` and `_displays`).

## Acceptance

- `print(ask(R(9)), ask(R(1)), put())` in the test program prints `1 0 3` and
  exits 0 on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part11 -- python3 test_formal_structs_asked.py dict_add_key_after_replace

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today the
built program stops with exit 1 (`no room` message).
