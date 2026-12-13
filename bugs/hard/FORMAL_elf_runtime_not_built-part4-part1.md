SPLIT: FORMAL_elf_runtime_not_built-part4-part1-part1, FORMAL_elf_runtime_not_built-part4-part1-part2 (landed: the ELF runtime-library selection is pinned host-independently by test_formal_runtime_elf_select_1.py, _2.py and _3.py; its doc is deleted), FORMAL_elf_runtime_not_built-part4-part1-part3

# FORMAL ELF: a word-shaped runtime call builds and binds as an ELF image (Linux host)

Part 1 of bugs/hard/FORMAL_elf_runtime_not_built-part4.md (which carries the SPLIT line).
Prerequisites on master: the ELF runtime library on the ELF link line (part2 `704e9d578`,
part3 `f240fbe91` of FORMAL_elf_runtime_not_built).

## Goal

`compile_formal(<source calling a word-shaped mojo_* helper>, fmt="elf")` must complete on a
Linux host: no `FormalBuildError`, no dangling runtime symbol, the bind audit reports the
runtime symbols bound, and the image's `DT_NEEDED` names the runtime library. This part is
the build-and-bind half only; executing the image is part2.

Why it is Linux-only: `formal/build.py::_runtime_library_for` offers nothing on a cross-host
ask (`fmt != default_format(arch)`), and `runtime_dylib` builds the runtime with the host
toolchain into the host container. On this darwin/arm64 worker the ELF path is refused by
design, so this part's test can only be proved on a Linux runner.

## Acceptance

- `compile_formal(<word-shaped mojo_* helper call>, fmt="elf")` on a Linux host returns an
  image without raising `FormalBuildError`.
- The bind audit passes with the runtime symbols reported bound (not "dangling").
- Read back from the produced file, `DT_NEEDED` contains the runtime library's name
  (the `elf.DT_NEEDED` entries, via `formal/elf.py::_dyn_entries`).
- Any code fix needed to reach this is in `formal/build.py` on the runtime/bind path, and
  the same commit adds the test below. A refusal must not be replaced by an image that
  merely builds; the bind and DT_NEEDED checks are the proof.

## Done when

New test `test_formal_elf_runtime_bind.py` (added by this part) compiles the word-shaped
helper program with `fmt="elf"`, asserts no `FormalBuildError`, asserts the bind audit
reports the runtime symbols bound, and asserts `DT_NEEDED` names the runtime library.
Run on a Linux host:

    python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py

It must exit 0 on Linux. On darwin it reports the skip and that skip does NOT count as
the part being done; the run must happen on a Linux runner.

## Status

- Split from bugs/hard/FORMAL_elf_runtime_not_built-part4.md on 2026-12-10. Nothing landed yet.
- 2026-12-10: landed `test_formal_elf_runtime_bind.py` (the Done-when test, as specified:
  compile with `fmt="elf"`, no `FormalBuildError`, `mojo_strlen` in `runtime_calls`, runtime
  library on the link line, `DT_NEEDED` read back via `formal/elf.py` helpers). On darwin it
  prints SKIP and exits 0 with 0 checks, which does NOT count as done. Not yet run on Linux, so
  this doc stays open. No `formal/build.py` change landed: whether the ELF bind path has a real
  defect is unknown until the test runs on Linux. Next step: run
  `python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py`
  on a Linux runner. If it passes, delete this doc in that commit. If it fails, the failure
  names the defect: fix it in `formal/build.py` on the `_runtime_library_for` / bind path.
