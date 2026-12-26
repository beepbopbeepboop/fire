# FORMAL: an object's dict field looked up by a method with an undeclared key (part 14)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A class method whose key parameter declares no type and which looks it up in
the object's dict field (`self.d = {"ab": 8, "cd": 9}; def has(self, k): return
1 if k in self.d else 0`) must compare the key by text when a caller passes a
string it composed in another image. Today `b.has(mk("a", "b"))` returns `0`
instead of CPython's `1` (see `formal/key_text.py::_Keys`, `for_other_units`).

## Acceptance

- `b.has("ab")` and `b.has(mk("a", "b"))` print `1 1` on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part14 -- python3 test_formal_structs_asked.py library_field_key_text

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today it
fails with `printed '1 0' ... want CPython's '1 1'`.
