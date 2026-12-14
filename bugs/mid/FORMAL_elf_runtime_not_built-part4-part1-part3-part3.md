# FORMAL ELF: the real runtime builds, binds and is named in DT_NEEDED on a Linux host (Linux runner)

Part 3 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part1-part3.md (see its SPLIT line).
Depends on part1 (the Linux runtime link command pinned) and part2 (the ELF build/bind/`DT_NEEDED`
wiring pinned against a tree-emitted runtime library). Both are host-independent; this part is the
one thing they cannot prove.

## Goal

Close the parent doc's acceptance with the real artifact: on a Linux host,
`test_formal_elf_runtime_bind.py` builds the runtime through `runtime_dylib` with the host
toolchain, a tree program calling a word-shaped `mojo_*` helper is compiled with `fmt="elf"`, its
bind audit reports the name bound, and the produced image's `DT_NEEDED` names the runtime library —
all read back from the real files. Nothing in this part is a new test: the test already exists
(`test_formal_elf_runtime_bind.py`, `37647af49`) and is what the parent doc's `## Done when`
names. This part exists so the Linux-only execution is its own unit of work rather than the tail of
a doc that also carries host-independent pins.

## Acceptance

- The Done-when command exits 0 on a Linux host and prints `5/5 checks passed`: the image returns,
  `mojo_strlen` is in `runtime_calls`, the runtime library is on the link line, `DT_NEEDED` read
  back from the file names it, and every linked library is a `DT_NEEDED`.
- A Darwin run prints `SKIP host container is 'macho', not ELF` with `0/0 checks passed`. That is
  NOT evidence and does NOT close this part; the run must be on a Linux runner (arm64 or x86_64 —
  the test asks for the host's normalized arch, so either works).
- If the command fails, the stage the failure names is the file to fix, per the parent doc's Stage
  A-D guide: A = the runtime build (`runtime_dylib`/`_dylink`), B = the manifest/export read
  (`runtime_manifest`/`elf_dylib_exports`), C = selection and the link line
  (`_runtime_library_for`, `_audit_link_line_containers`), D = `DT_NEEDED` in the file
  (`build_elf`/`elf_needed`). Fix the stage that handed the wrong thing downstream; never patch the
  audit, the expected list, or the test to pass. If the stage's defect is too large for an easy
  round, file it as its own `bugs/` doc with the failing output and this part stays open.

## Done when

The existing test exits 0 on a Linux host:

    python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py

The controller must route this part to a Linux runner; it cannot be closed from a darwin worktree.
When it passes, `git rm` this doc (and the parent `bugs/hard/FORMAL_elf_runtime_not_built-part4-part1-part3.md`
if parts 1 and 2 are also gone), then run `python3 tools/dangling_doc_refs.py --ratchet`.

## Status

- Planned 2026-12-12 by the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part1-part3.md.
  Nothing run on Linux yet. Parts 1 and 2 land the host-independent halves of this proof; this part
  is the real toolchain build and the real image.
