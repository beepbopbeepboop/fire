# FORMAL: container comparisons of text keys compare by text (part 16)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A library function comparing two sets of strings (`a == b`, `a <= b`) must
compare their elements by text rather than by word address. Today `eq({"ab"},
{"ab"})` returns `0` instead of `1` and `le({"ab"}, {"ab", "cd"})` is also
word-based (see `formal/key_text.py` and the set/dict comparison lowering in
`formal/spelled_out.py` / the backends).

## Acceptance

- `print(eq({"ab"}, {"ab"}), le({"ab"}, {"ab", "cd"}))` prints `1 1` on both
  architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part16 -- python3 test_formal_structs_asked.py library_container_compare_text

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today it
fails with `printed '0 1' ... want CPython's '1 1'`.
