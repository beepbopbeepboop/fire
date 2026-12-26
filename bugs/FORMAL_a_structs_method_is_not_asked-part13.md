# FORMAL: a dict handed to a library function declaring neither parameter (part 13)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

A dict and key handed to a library function that declares neither parameter
(`def given(d, k): return 1 if k in d else 0`), where the dict is made and the
key composed inside the library, must compare the key by its text: the test's
`given({"ab": 1}, "a" + "b".lstrip())` must return `1` as CPython does, not `0`
from a word comparison. See `formal/key_text.py` and
`formal/module_variables.py::unstated_keys`.

## Acceptance

- The library program prints `1` and exits 0 on both architectures.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part13 -- python3 test_formal_structs_asked.py library_dict_param_key_text

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today it
fails with `printed '0' ... want CPython's '1'`.
