SPLIT: FORMAL_elf_runtime_elf_select-part1, FORMAL_elf_runtime_elf_select-part2 and FORMAL_elf_runtime_elf_select-part3, all landed and pinned by test_formal_runtime_elf_select_1.py, test_formal_runtime_elf_select_2.py and test_formal_runtime_elf_select_3.py respectively (each passes on the current tree and needed no code change)

# FORMAL ELF: the runtime-library selection for an ELF ask is pinned (host-independent)

Part 2 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part1.md (see its SPLIT line).
Prerequisites on master: part2 `704e9d578` and part3 `f240fbe91` of FORMAL_elf_runtime_not_built.

## Goal

`formal/build.py::_runtime_library_for(ordered, arch, fmt)` is the decision that puts the runtime
library on the link line for a word-shaped `mojo_*` call, and that decision is what the bind audit
reads back as `runtime_calls`. On a darwin worker the ELF branch is unreachable by design, so no
test on the pool can see it today. This part pins the decision with the host seam injected:
`default_format` and `runtime_library` are replaced by the test with a Linux-shaped answer, and the
test asserts what `_runtime_library_for` returns. It proves the SELECTION, not that the real Linux
runtime builds; that is part3's job.

## Acceptance

With `formal.build.default_format` patched to return `'elf'`, and `formal.build.runtime_library`
patched to return a fake core library `{"install_name": "libmojostdlib.so", "map": {"mojo_strlen": ...}}`:

- `_runtime_library_for([<function whose body calls mojo_strlen("hello")>], 'arm64', 'elf')` returns
  the fake core library as its first entry, and `mojo_strlen` is among the covered names.
- The same call with a program that calls no `mojo_*` helper and no capturing lambda returns `([], [])`.
- A cross-host ask, `fmt='elf'` with `default_format` patched to return `'macho'`, returns `([], [])`:
  the refusal by design stays a refusal, and this test is what stops a later change from turning it
  into an image that merely builds.

If the real function disagrees with any line above, the function is the defect: fix it on the
selection path in `formal/build.py` in the same commit. Do not change the test's expectations to match.

## Done when

New test `test_formal_runtime_elf_select.py`, run as:

    python3 test_formal_runtime_elf_select.py

It exits 0 on darwin and on Linux (the seams make it host-independent; it never builds a toolchain
runtime). Its last line is `N/N checks passed`.
