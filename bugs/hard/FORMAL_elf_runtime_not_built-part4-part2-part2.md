SPLIT: FORMAL_elf_runtime_not_built-part4-part2-part2-part1, FORMAL_elf_runtime_not_built-part4-part2-part2-part2

# FORMAL ELF: a word-shaped mojo_* helper ELF image runs and exits with the interpreter's value (Linux runner only)

Part 2 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2.md (see its SPLIT line).
Depends on the x86-64 ELF exit-status convention (the startup stub calls `exit` with `main`'s value;
pinned by `test_formal_elf_exit_status.py`; the arm64 half is bugs/FORMAL_elf_arm64_entry_returns_to_kernel.md) and on
FORMAL_elf_runtime_not_built-part4-part1 (its three parts: the build and bind of the same program,
which must land first so an ELF image exists to run).

## Goal

The ELF image produced by `compile_formal(<word-shaped mojo_* helper program>, fmt="elf")` runs on
a Linux host and exits with the same value `python3 fire.py run` gives for that program. A refusal
replaced by an image that computes a wrong number is the failure this part must not produce.

## Acceptance

- `compile_formal(<word-shaped mojo_* helper program>, fmt="elf")` returns an image on Linux, and
  that image is executed; its exit code equals the exit code of `python3 fire.py run` on the same
  source (the test computes the expected value by running that interpreter).
- Read back from the file, `DT_NEEDED` (via `formal/elf.py::_dyn_entries`) names the runtime library,
  and execution does not fail with a missing-library error from the loader.
- Any defect the run exposes (runtime call ABI, return-value handling, library path) is fixed on the
  ELF path of `formal/build.py` or `formal/elf.py`, and the new test covers it in the same commit.

## Done when

New test `test_formal_elf_runtime_run.py` (added by this part) builds the program with
`fmt="elf"`, executes the image, and compares its exit code with the interpreter's. Run on a Linux
host:

    python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py

It must exit 0 on Linux. On darwin the test prints SKIP, which does NOT count as the part being done.
The controller must route this part to a Linux runner.

## Status

- Replanned 2026-12-11 from bugs/hard/FORMAL_elf_runtime_not_built-part4-part2.md. Nothing run on
  Linux yet. Steps, in order: (1) wait for the build-and-bind part (part4-part1 and its parts) to
  land; (2) add `test_formal_elf_runtime_run.py` as described above; (3) run the Done-when command on
  Linux; (4) if it exits 0 and the exit codes match, `git rm` this doc and run
  `python3 tools/dangling_doc_refs.py --ratchet`.
