# FORMAL: a library's set .remove and .discard (part 20)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A library function receiving a set of strings (`s`) and a key (`k`) with no
declared types must lower `s.remove(k)` and `s.discard("cd")` with text-key
comparison; the set drops the named elements and `len(s)` is right. Today the
backend refuses `remove` and `discard` as methods it does not lower on a value
receiver (see the set method lowering in the arm64/x86_64 backends and
`formal/key_text.py`).

## Acceptance

- `go({"ab", "cd", "ef"}, "ab")` with `s.remove(k); s.discard("cd"); return
  len(s)` prints `1` and exits 0 on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part20 -- python3 test_formal_structs_asked.py set_remove_discard

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today both
architectures refuse the build at `s.remove()`.
