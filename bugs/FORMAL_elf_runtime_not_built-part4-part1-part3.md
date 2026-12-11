# FORMAL ELF: a word-shaped runtime call builds and binds as an ELF image (Linux runner only)

Part 3 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part1.md (see its SPLIT line).
Depends on FORMAL_elf_runtime_not_built-part4-part1-part1 and -part2 (the image-format and selection
pins), and on master's `704e9d578` and `f240fbe91`.

## Goal

The end-to-end build-and-bind proof: `compile_formal(<source calling a word-shaped mojo_* helper>,
fmt="elf")` completes on a Linux host, the bind audit reports the runtime symbol bound, and the
image's `DT_NEEDED` names the runtime library. The test is already on master
(`test_formal_elf_runtime_bind.py`, commit `37647af49`); this part is the run on a Linux host and
whatever defect that run exposes.

**Routing:** this part cannot be closed on a darwin/arm64 worker. `_runtime_library_for` offers
nothing on a cross-host ask, `runtime_dylib` builds the runtime with the host toolchain, and the
test prints SKIP on darwin. A darwin run is NOT evidence for this part. The controller must send
it to a Linux runner. The worker that picks it up on Linux runs the Done-when command, then either
deletes this doc (exit 0) or fixes the defect it names.

## Acceptance

- `compile_formal(<word-shaped mojo_* helper call>, fmt="elf")` on a Linux host returns an image
  without raising `FormalBuildError`.
- The bind audit passes, with the runtime symbol in `runtime_calls` and not reported dangling.
- Read back from the produced file, `DT_NEEDED` contains the runtime library's name.
- Any code fix is in `formal/build.py` on the runtime/bind path, and the test is what proves it.
  A refusal must not be replaced by an image that merely builds; the bind and DT_NEEDED checks are
  the proof.

## Done when

`test_formal_elf_runtime_bind.py` (existing) exits 0 on a Linux host:

    python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py

A darwin run that prints SKIP does not close this part.

## Status

- Replanned 2026-12-11 from bugs/hard/FORMAL_elf_runtime_not_built-part4-part1.md. Nothing run on
  Linux yet; the test file is on master as `37647af49`.
