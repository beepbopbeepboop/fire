# FORMAL ELF: runtime library selection for ELF with mojo_* call (host-independent)

Part 1 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part1-part2.md.

## Goal

`formal/build.py::_runtime_library_for(ordered, arch, fmt)` is the decision that puts the runtime
library on the link line for a word-shaped `mojo_*` call. On a darwin worker the ELF branch is
unreachable by design (`default_format` returns `'macho'`), so no test on the pool can see it today.
This part pins the selection for a program that calls a word-shaped helper (`mojo_strlen`), with the
host seam injected: `default_format` and `runtime_library` are patched by the test to return a
Linux-shaped answer, and the test asserts what `_runtime_library_for` returns. It proves the
SELECTION, not that the real Linux runtime builds.

## Acceptance

With `formal.build.default_format` patched to return `'elf'`, and `formal.build.runtime_library`
patched to return a fake core library `{"install_name": "libmojostdlib.so", "map": {"mojo_strlen": {"signature": "int mojo_strlen(const char*)", "kind": 0}}}`:

- `_runtime_library_for([<function whose body calls mojo_strlen("hello")>], 'arm64', 'elf')` returns
  the fake core library as its first entry, and `mojo_strlen` is among the covered names.

If the real function disagrees, the function is the defect: fix it on the selection path in
`formal/build.py` in the same commit. Do not change the test's expectations to match.

## Done when

New test `test_formal_runtime_elf_select_1.py`, run as:

    python3 test_formal_runtime_elf_select_1.py

It exits 0 on darwin and on Linux (the seams make it host-independent; it never builds a toolchain
runtime). Its last line is `1/1 checks passed`.