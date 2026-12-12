# FORMAL ELF: runtime library selection refuses cross-host ELF ask (host-independent)

Part 3 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part1-part2.md.

## Goal

`formal/build.py::_runtime_library_for(ordered, arch, fmt)` must refuse a cross-host ask: when
`fmt='elf'` but `default_format` (the host's native format) returns `'macho'`, the function must
return `([], [])`. This is the refusal by design — the host toolchain cannot build an ELF runtime
on a macOS host. This part pins that refusal with the host seam injected, so the test runs on any
host and prevents a later change from silently turning the refusal into an image that merely builds.

## Acceptance

With `formal.build.default_format` patched to return `'macho'` (simulating a macOS host), and
`formal.build.runtime_library` patched to return a fake core library:

- `_runtime_library_for([<function whose body calls mojo_strlen("hello")>], 'arm64', 'elf')` returns
  `([], [])`.

If the real function disagrees, the function is the defect: fix it on the selection path in
`formal/build.py` in the same commit. Do not change the test's expectations to match.

## Done when

New test `test_formal_runtime_elf_select_3.py`, run as:

    python3 test_formal_runtime_elf_select_3.py

It exits 0 on darwin and on Linux (the seams make it host-independent; it never builds a toolchain
runtime). Its last line is `1/1 checks passed`.