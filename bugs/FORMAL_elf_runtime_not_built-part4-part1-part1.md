# FORMAL ELF: DT_NEEDED round-trip for a runtime library on an ELF image (host-independent)

Part 1 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part1.md (see its SPLIT line).
Prerequisites on master: part2 `704e9d578` and part3 `f240fbe91` of FORMAL_elf_runtime_not_built.

## Goal

The image-side half of the ELF acceptance, provable on any host with no Linux toolchain: an ELF
image built with the runtime library among its dependencies carries that library's SONAME as a
`DT_NEEDED` entry, read back from the file, in the order `formal/elf.py::elf_needed` gives.
This part does not touch `_runtime_library_for` or the bind audit; it pins the writer and the
reader against each other, so part3's Linux run can only fail on the bind path, not on the
image format.

## Acceptance

- Building an ELF image with `formal/elf.py` (`build_elf` or `build_elf_dylib`, whichever the
  `compile_formal` ELF branch uses for a formal program) with `external_syms` naming a `mojo_*`
  symbol and `deps=['libmojostdlib.so']` (or the runtime library's real install name) yields bytes
  whose `DT_NEEDED` list, read back from the file through `formal/elf.py::_dyn_entries` and the
  `.dynstr` decode, is exactly `elf.elf_needed(deps, True)`.
- The read-back decode is ONE function. `test_formal_elf_runtime_bind.py::needed_names` already
  does this decode; if this part needs it too, move it into `formal/elf.py` (public name) and have
  both tests import it. No second copy.
- If the round-trip disagrees with `elf_needed`, the disagreement is the defect: fix the writer in
  `formal/elf.py` in the same commit, and say which side was wrong in the commit message.

## Done when

New test `test_formal_elf_needed_roundtrip.py`, run as:

    python3 test_formal_elf_needed_roundtrip.py

It exits 0 on darwin and on Linux (no toolchain, no skip). Its last line is `N/N checks passed`.
