# FORMAL ELF: runtime library selection for ELF with no mojo_* calls (host-independent)

Part 2 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part1-part2.md.

## Goal

`formal/build.py::_runtime_library_for(ordered, arch, fmt)` must return an empty selection when the
program calls no `mojo_*` helper and has no capturing lambdas. This part pins that the function
correctly returns `([], [])` for an empty program, with the host seam injected so the test runs on
any host.

## Acceptance

With `formal.build.default_format` patched to return `'elf'`, and `formal.build.runtime_library`
patched to return a fake core library (same as part1):

- `_runtime_library_for([<function with empty body>], 'arm64', 'elf')` returns `([], [])`.

If the real function disagrees, the function is the defect: fix it on the selection path in
`formal/build.py` in the same commit. Do not change the test's expectations to match.

## Done when

New test `test_formal_runtime_elf_select_2.py`, run as:

    python3 test_formal_runtime_elf_select_2.py

It exits 0 on darwin and on Linux (the seams make it host-independent; it never builds a toolchain
runtime). Its last line is `1/1 checks passed`.