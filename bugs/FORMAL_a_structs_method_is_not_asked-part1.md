# FORMAL: a library gives its own struct to a function it imports (part 1)

Split from `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (hard — no slot:
opus).

## Goal

When a library module gives its own struct (one whose class has `__bool__`) to
a function it imports, that function's `if x:` must ask the struct's method.
`_formal_module_functions` (`formal/build.py`) calls `PATHS.settle` without the
imported functions and modules that `compile_formal` passes
(`formal/imports.py::imported_function_defs` /
`imported_module_function_defs`), so the library builds its call as if the
parameter were a word and answers `1` where CPython calls `T.__bool__` and
answers `0`.

## Acceptance

- A library module that imports `ask(x)` and calls `ask(T(1))` with its own
  struct `T` builds and runs with `T.__bool__` asked: `two.tell()` prints `0`
  as CPython does, not `1` from the word.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label asked-part1 -- python3 test_formal_structs_asked.py imported_function_handoff

`test_formal_structs_asked.py` (repo root) builds the program with
`formal.first_build` on arm64 and x86_64, runs it, and compares stdout against
CPython. It ends `formal structs asked: PASS=2 FAIL=0` and exits 0; today it
fails with `printed '1' ... want CPython's '0'`.
