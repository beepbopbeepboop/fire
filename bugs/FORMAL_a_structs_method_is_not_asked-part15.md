# FORMAL: a key of unstated kind in a container that holds one (part 15)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A library function whose container and key parameters declare no types
(`def has(xs, k): return 1 if k in xs else 0`) must compare by text when the
library calls it with a container of strings and a composed string key:
`has({"ab", "cd"}, "a" + "b".strip())` must return `1` as CPython does, not `0`
from a word comparison. The same gap exists for a tuple/list container holding
the key (see `formal/key_text.py`).

## Acceptance

- The library program prints `1` and exits 0 on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part15 -- python3 test_formal_structs_asked.py library_container_key_text

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today it
fails with `printed '0' ... want CPython's '1'`.
