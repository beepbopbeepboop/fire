# FORMAL ELF: runtime export manifest reads only Mach-O exports

Part 2 of bugs/hard/FORMAL_elf_runtime_not_built.md (see its SPLIT line).
Depends on the ELF arch check in `arches_of` (test_elf_arches.py), which reads e_machine from the header.

## Goal

`formal/build.py::runtime_manifest(dylib)` builds the manifest the link line
reads, and it reads the exports with `macho_dylib_exports(dylib)` and maps each
name with `_c_export_name`, which strips exactly one Mach-O leading underscore.
For an ELF shared object `macho_dylib_exports` yields nothing useful (it parses
a Mach-O export trie), so the manifest for an ELF runtime would be empty, and the
bind audit would then report every `mojo_*` symbol as unprovided even when the
library is present and correct.

`formal/elf.py::elf_dylib_exports(path)` already reads an ELF shared object's
defined symbols from the file. This part makes `runtime_manifest` choose the
reader by the file's container, and removes the leading-underscore step for
ELF, where the dynamic symbol name is already the C name.

## Acceptance

- `runtime_manifest(elf_so)` on a Linux-built ELF runtime shared object returns
  a manifest whose `exports` contain `mojo_strlen` (or any `mojo_*` entry the
  object really defines) with `symbol` equal to the C name, and `install` equal
  to `@rpath/<basename>` as today.
- The same function on a Mach-O dylib produces the same manifest it produced
  before this part, byte for byte (the Mach-O path must not change).
- The container is chosen by reading the file's magic (`\x7fELF` vs the Mach-O
  magic), not by the host platform, so a caller cannot get the wrong reader by
  running on the other OS. Reuse `formal/build.py::_container_family` if it
  already does this, rather than adding a second magic test.
- An ELF object with no `mojo_*` definitions produces an empty export list and
  no error.

## Done when

New test `test_formal_runtime_manifest_elf.py` (added by this part) builds a
one-function `mojo_probe` shared object with the host `gcc -shared -fPIC`,
calls `runtime_manifest` on it, and asserts `mojo_probe` is in the exports with
the C name. Run with:

    python3 test_formal_runtime_manifest_elf.py

It must exit 0 on a Linux host.
