# FORMAL ELF: pin that the `mojo_strlen` GOT slot is bound by a GLOB_DAT relocation on darwin (x86_64 ELF image)

Part 2 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part3.md (see its SPLIT line).
Replans the GOT binding step (2) of that doc into a host-independent file-property pin. Depends on
FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part3-part1 only for the shared image builder (see Acceptance).

## Goal

The `scale` call in the computed case reaches `mojo_strlen` through a GOT slot. That slot is only correct if the
produced ELF's dynamic relocation table has an `R_X86_64_GLOB_DAT` entry naming `mojo_strlen` whose `r_offset` is
that same slot address, and the dynamic symbol it names is an undefined FUNC. Pin that binding so a wrong slot,
a wrong symbol index, or a slot outside the writable segment fails on darwin.

## Acceptance

- A new test in `test_formal_elf_needed_roundtrip.py` (for example `test_got_slot_bound_to_mojo_strlen`) builds the
  x86_64 ELF image of the computed `scale` program through `formal/build.py::_make_codegen` /
  the ELF writer, with `mojo_strlen` as an external symbol, and reads the file back.
- Checks, all from the file bytes:
  (a) the `.rela.dyn` entry with type `R_X86_64_GLOB_DAT` whose symbol index maps (via `.dynsym`) to the name
      `mojo_strlen` exists exactly once;
  (b) its `r_offset` equals the GOT slot address `formal/elf.py::compute_got_addrs` returns for `mojo_strlen`;
  (c) the `.dynsym` entry for that index is `SHN_UNDEF` and `STT_FUNC`;
  (d) the slot address lies inside a PT_LOAD segment with write permission.
- Reuse part1's image builder: factor the image construction out of `test_formal_elf_exit_status.py` into one
  shared helper, and import it from both tests. Do not copy the builder body into this file.
- Existing `test_formal_elf_needed_roundtrip.py` checks are unchanged; no expected value is touched.
- If a check fails, it names the wrong-exit locus (GOT binding) and the fix goes in `formal/elf.py` in the same
  commit, with this pin covering it. If the pin is green on arrival, the locus is ruled out: the landing deletes
  this doc with the test and invents no fix.

## Done when

`test_formal_elf_needed_roundtrip.py` exits 0 on darwin with the new GOT-binding check among the passing checks:

    python3 tools/memslot.py --gb 8 --label formal-elf-got -- python3 test_formal_elf_needed_roundtrip.py

This is a host-independent pin, not the Linux x86_64 Done-when of the original doc, which the controller routes
to a Linux x86_64 runner.
