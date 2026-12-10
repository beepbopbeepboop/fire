# FORMAL ELF: runtime_library returns the ELF runtime on an ELF link line

Part 3 of bugs/hard/FORMAL_elf_runtime_not_built.md (see its SPLIT line).
Depends on the ELF arch check in `arches_of` (test_elf_arches.py) and on part2.

## Goal

`formal/build.py::runtime_library(arch, fmt)` returns `None` for any
`fmt != "macho"`, and `_runtime_library_for` returns no libraries for any
`fmt != "macho"` (its `if not named and not has_captures or fmt != "macho"`
guard). So an ELF image never gets the runtime on its link line, and the
refusal at the bind audit is the only outcome. This part removes both gates for
the ELF container: on a Linux host, `runtime_library(arch, "elf")` builds the
ELF runtime with `build_stdlib_dylib.runtime_dylib(arch=arch)` and returns its
manifest through `load_dylib_manifests`, the same route the Mach-O path uses.

The container guard stays where it is needed: `_audit_link_line_containers`
must still refuse a library whose container differs from `fmt`. A Mach-O
runtime library on an ELF line is still refused; only the ELF one is now
offered.

The `DEBUG _runtime_library_for:` stderr prints in this function are on the
exact path this part edits, and they fire on every compile. Remove them here.

## Acceptance

- On a Linux host, `runtime_library("x86_64", "elf")` returns a manifest dict
  (not `None`) whose `path` is an ELF file and whose `map` contains the
  `mojo_*` names the runtime defines (e.g. `mojo_strlen`).
- `_runtime_library_for(ordered, "x86_64", "elf")` returns the runtime library
  for a program that calls a word-shaped `mojo_*` helper, instead of `([], [])`.
- `runtime_library("arm64", "macho")` and the Mach-O `_runtime_library_for`
  results are unchanged.
- The old pin in `test_formal_runtime_link.py` that asserts
  `runtime_library('arm64', 'elf') is None` is updated to the new contract (it
  pins the refusal this part removes). It is NOT deleted: it is replaced by an
  assertion that the ELF library is returned on a Linux host and is refused by
  `_audit_link_line_containers` on a Mach-O host.
- No `DEBUG _runtime_library_for` line remains in `formal/build.py`.

## Done when

The updated section of `test_formal_runtime_link.py` (the ELF runtime-library
case near its line 432, plus a new `_runtime_library_for` ELF case) passes. Run
with:

    python3 test_formal_runtime_link.py

It must print PASS for the ELF cases and exit 0 on a Linux host.
