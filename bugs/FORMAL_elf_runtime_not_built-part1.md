# FORMAL ELF: the runtime-library architecture check reads only Mach-O

Part 1 of bugs/hard/FORMAL_elf_runtime_not_built.md (see its SPLIT line).
Parts 2-4 depend on it in this order: 1, 2, 3, 4.

## Goal

The ELF runtime build (`build_stdlib_dylib.runtime_dylib`, Linux branch: `gcc
-shared -fPIC`) produces a real ELF shared object, and then refuses itself.
`build_stdlib_dylib.arches_of` asks `lipo -archs`, falling back to `file -b`,
and parses the answer for Mach-O architecture names. On Linux, `file -b` says
`ELF 64-bit LSB shared object, x86-64, ...`, so the set comes back empty and
`_arch_or_die` raises "not x86_64" for an artifact that is exactly right.
Every ELF build of the runtime therefore dies in the arch check before any
symbol is looked at.

This part makes `arches_of` container-aware: for an ELF file it reads the
`e_machine` field of the ELF header directly and maps it to the project's arch
names. It does not change the Mach-O path.

## Decision (applies to parts 1-4)

The ELF runtime is built by the ELF host's own toolchain: `gcc -shared` on a
Linux host, which is the branch `runtime_dylib` already has. A macOS host cannot
produce a Linux ELF runtime: there is no ELF linker, no Linux sysroot
(`clang -target x86_64-linux-gnu -c runtime/fire_runtime.c` fails on
`stdio.h`), and no container runtime (`docker` is absent). A macOS-host
cross-build is therefore OUT of this plan; the parts' tests run on a Linux
host, and on macOS they are expected to fail with the measured reason rather
than pass.

## Acceptance

- `build_stdlib_dylib.arches_of(path)` on a file whose first 64 bytes are a
  valid ELF64 header with `e_machine = 0x3e` (x86-64) and `e_machine = 0xb7`
  (aarch64) returns `frozenset({'x86_64'})` / `frozenset({'arm64'})`, using the
  project's own arch spelling (check `normalize_arch`), with no `lipo` or `file`
  call on that path.
- On a Linux host, `arches_of` of a `gcc -shared` object built for the host
  arch contains that arch, so `_arch_or_die(out, arch, ...)` passes.
- The Mach-O path is unchanged: `arches_of` of a Mach-O still goes through
  `lipo` as before.
- An unknown `e_machine` or a non-ELF, non-Mach-O file returns the empty set
  (the existing "UNKNOWN, do not claim" contract), not a guess.

## Done when

New test `test_elf_arches.py` (added by this part) covers the synthetic
fixtures above and one real gcc-built object on Linux. Run with:

    python3 test_elf_arches.py

It must print a PASS line for every case and exit 0 on a Linux host.
