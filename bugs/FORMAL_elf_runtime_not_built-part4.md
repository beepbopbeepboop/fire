# FORMAL ELF: a word-shaped runtime call builds, binds and runs as an ELF image

Part 4 of bugs/hard/FORMAL_elf_runtime_not_built.md (see its SPLIT line).
Depends on the ELF arch check in `arches_of` (test_elf_arches.py), part2 and part3.

## Goal

With parts 1-3 in, the ELF runtime library is on the ELF link line, but nothing
has yet proved that an ELF image with a runtime call actually builds, binds the
runtime symbols through the bind audit, and runs with the right answer. This
part is that end-to-end proof and whatever small fix it exposes. It is the
acceptance the original doc names: `fmt="elf"` builds of a program that calls a
runtime helper stop refusing at the bind audit.

The t-string case from the original doc (`mojo_template_new` /
`mojo_interpolation_new`) is NOT in this part; it is a separate program with its
own runtime surface. This part uses a word-shaped `mojo_*` helper that
`test_formal_runtime_link.py` already uses on the Mach-O path.

## Acceptance

- `compile_formal(<source calling a word-shaped mojo_* helper>, fmt="elf")` on a
  Linux host completes: no `FormalBuildError`, no dangling runtime symbol, and
  the bind audit reports the runtime symbols bound.
- The produced ELF image lists the runtime library in its `DT_NEEDED` entries
  (read back from the file), so the loader has a dependency to open.
- Executing the image on the Linux host exits with the same value the
  interpreter gives for that program (the test computes the expected value by
  running the same source through `python3 fire.py run`). A refusal replaced by
  an image that computes the wrong number is the failure this part must not
  produce.
- Any fix needed to reach this result is in the code path of parts 1-3 or the
  bind audit itself, and is covered by a test added in the same commit.

## Done when

New test `test_formal_elf_runtime_bind.py` (added by this part) compiles the
program with `fmt="elf"`, checks the bind audit passes and `DT_NEEDED` names the
runtime library, runs the image, and compares its exit code with the
interpreter's. Run with:

    python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py

It must exit 0 on a Linux host.
