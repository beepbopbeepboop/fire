# FORMAL: a module dict's computed-key stores beyond 256 pairs (part 12)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A module variable's dict whose computed-key store (`D[i] = i`) runs in a
bounded loop of 300 iterations must hold all 300 entries instead of stopping at
the `_COMPUTED_ROOM = 256` pairs `formal/module_variables.py::note_room`
reserves. Today the program builds but stops at runtime with a message that
there is room for only 256 pairs; CPython prints `300` and exits 0. Make the
room reflect the source's loop (or otherwise make the store succeed) rather
than a fixed cap.

## Acceptance

- `D = {}; def go(): global D; for i in range(300): D[i] = i; return len(D);
  print(go())` prints `300` and exits 0 on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part12 -- python3 test_formal_structs_asked.py module_dict_many_keys

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today the
built program stops with exit 1.
