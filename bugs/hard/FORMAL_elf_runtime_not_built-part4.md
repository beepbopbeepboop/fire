SPLIT: FORMAL_elf_runtime_not_built-part4-part1, FORMAL_elf_runtime_not_built-part4-part2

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

## Status

- 2026-12-10 (worker bug-formal-elf-runtime-not-built-part4): BLOCKED, nothing landed.
  - Prerequisites are not on master. `formal/build.py::runtime_library` still has
    the `fmt != "macho"` gate (~line 22224) and `_runtime_library_for` still prints
    the `DEBUG _runtime_library_for:` lines (~22348-22406). The part2 and part3
    branches (`work/bug-formal-elf-runtime-not-built-part2`, `...-part3`) hold that
    work (`74b34f946`, `da6657530`, and the part2 commits) and were filed as
    "cannot land (conflicts with master)" in `bugs/LAND-formal-elf-runtime-not-built-part{2,3}.md`.
  - The Done-when test must exit 0 on a Linux host, and it runs an x86_64 ELF image.
    The worker host is darwin/arm64 with no Linux runner, no docker, no qemu, no
    `ld.lld` and no x86_64 ELF cross toolchain, so the run step cannot be verified here.
  - Next step: land (or adapt) parts 2 and 3 first, then on a Linux host add
    `test_formal_elf_runtime_bind.py` as specified above and run it. Nothing in
    this doc's Done-when test should be written against darwin, where it can only skip.
- 2026-12-10 (worker bug-formal-elf-runtime-not-built-part4-2): still BLOCKED, re-measured.
  - `git merge-tree --write-tree master work/bug-formal-elf-runtime-not-built-part2`
    conflicts: the then-live part2 doc (the runtime-manifest bug; since landed
    in 704e9d578 and deleted with its fix) (modify/delete) and
    `bugs/OPEN_WORK.md` (content). For part3: the then-live part3 doc (the
    `runtime_library` ELF-runtime bug; since landed in f240fbe91 and deleted
    with its fix) (modify/delete). The code hunks (`formal/build.py`, runtime
    manifest) do not conflict textually; the conflicts are doc-level and belong
    to the LAND lanes for those parts. Landing those is not in this
    worker's claim, so nothing was changed for them here.
  - Host is still darwin/arm64 with no `ld.lld`, docker or `qemu-x86_64`, so the Done-when
    test cannot be run here. Next step is unchanged: land part2/part3 (their owners), then
    add `test_formal_elf_runtime_bind.py` on a Linux host.
- 2026-12-10 (worker fix-gate-doc-refs): the prerequisite blockers above have
  since landed — part2 in 704e9d578 and part3 in f240fbe91, both docs deleted
  with their fixes — so the citations in the bullet above are retargeted to
  those landing commits. What is left is only the Linux-host blocker: this
  part's Done-when test must run an x86_64 ELF image, which this darwin/arm64
  host cannot do.
