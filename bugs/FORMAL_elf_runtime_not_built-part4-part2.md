# FORMAL ELF: an ELF image with a runtime call executes and exits with the interpreter's value

Part 2 of bugs/hard/FORMAL_elf_runtime_not_built-part4.md (which carries the SPLIT line).
Depends on FORMAL_elf_runtime_not_built-part4-part1 (the build and bind of the same program).

## Goal

The ELF image produced by `compile_formal(..., fmt="elf")` for a word-shaped `mojo_*`
helper call must run on a Linux host and exit with the same value the interpreter gives
for that program. A refusal replaced by an image that computes a wrong number is the
failure this part must not produce.

## Acceptance

- The image from `compile_formal(<word-shaped mojo_* helper program>, fmt="elf")` is
  executed on a Linux host and exits with the code `python3 fire.py run` gives for the
  same source (the test computes the expected value by running that interpreter).
- The loader opens the runtime library named in `DT_NEEDED`; execution does not fail
  with a missing-library error.
- Any fix needed (runtime call ABI, return-value handling, library path) is in the
  ELF path of `formal/build.py` or `formal/elf.py` and is covered by the test in the
  same commit.

## Done when

New test `test_formal_elf_runtime_run.py` (added by this part) builds the program with
`fmt="elf"`, executes the image, and compares its exit code with the interpreter's. Run
on a Linux host:

    python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py

It must exit 0 on Linux. On darwin the test reports a skip, which does NOT count as the
part being done; the run must happen on a Linux runner.

## Status

- Split from bugs/hard/FORMAL_elf_runtime_not_built-part4.md on 2026-12-10. Nothing landed yet.
