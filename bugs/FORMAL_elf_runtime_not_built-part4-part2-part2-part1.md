# FORMAL ELF: a literal-returning word-shaped helper ELF image runs and exits with the interpreter's value (Linux runner)

Part 1 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2.md (see its SPLIT line).
Prerequisite on master: the build-and-bind half, `test_formal_elf_runtime_bind.py` (already in the tree),
which proves `compile_formal(<mojo_strlen helper>, fmt="elf")` returns an image with `DT_NEEDED`
naming the runtime library. This part consumes that image and executes it.

## Goal

Create the execution harness `test_formal_elf_runtime_run.py` and prove the simplest case end to end on
a Linux host: `def main(): return mojo_strlen("hello")` built with `fmt="elf"` is executed, the loader
does not fail with a missing-library error, and the image's exit code equals the exit code of
`python3 fire.py run` on the same source. Nothing in the harness is specific to one program; part2 adds
the computed-value case to the same table.

## Acceptance

- `test_formal_elf_runtime_run.py` builds the program (the same `PROGRAM` string as
  `test_formal_elf_runtime_bind.py`; import it or move it to one shared constant, do not copy it) with
  `compile_formal(..., fmt="elf")` for the host's normalized arch (`target_arch.normalize_arch`), as the bind
  test does.
- It reads `DT_NEEDED` back from the file with `formal/elf.py::dt_needed_names` and asserts the runtime
  library's name is among them.
- It writes the image to a temp file, marks it executable, and runs it with `subprocess`. It asserts the
  process did not fail in the loader: stderr does not contain a shared-library load error, and the exit
  status is not a loader status.
- It computes the expected value by running `python3 fire.py run` on the same source text and asserts the
  image's exit code equals that value.
- Any defect the run exposes (runtime call ABI, return-value handling, library path on the link line) is
  fixed on the ELF path of `formal/build.py` or `formal/elf.py` in the same commit, with the test covering
  it. A defect too large for an easy part is filed as a bug doc under `bugs/` and this part is PARTIAL;
  it is not papered over by changing the expected value.

## Done when

New test `test_formal_elf_runtime_run.py` (added by this part) exits 0 on a Linux host, with its last line
`N/N checks passed`:

    python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py

On darwin the EXECUTION half prints SKIP and adds no checks (the ELF runtime is built by the host
toolchain and an ELF ask is refused by design), while the host-independent half still runs for every
case. A darwin pass does NOT count as the part being done. The controller must route this part to a
Linux runner.

## Status

- Planned 2026-12-11 by the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2.md. Nothing
  run on Linux yet; no code changed.
- 2026-12-12 (darwin, worker `-p`; PARTIAL — the harness is in the tree, the Linux run is still
  open). `test_formal_elf_runtime_run.py` landed (commit `6f3f0f0af`, a cherry-pick of the
  original lane commit) with a `CASES` table: the
  literal case above and the computed case from `FORMAL_elf_runtime_not_built-part4-part2-part2-
  part2.md`. For each case it builds the image with `compile_formal(..., fmt="elf")` for the host
  arch, reads `DT_NEEDED`, `DT_RUNPATH` and `PT_INTERP` back from the FILE, checks the startup stub
  leaves via an `exit` call below `func_offset`, and on an ELF host executes the image and compares
  its exit status with the value the case's Python twin PRINTS (not `fire.py run`; the measured
  reason is in the harness docstring: `fire.py run` rejects `mojo_strlen` as an unknown declaration
  and its exit code never carries `main`'s return value, so the twin is the oracle). The
  ELF-runnability work it depends on (PT_INTERP,
  DT_RUNPATH, congruent/mapped PT_LOADs) landed in the same branch; the part2 doc's Status records
  it. On this darwin host the harness is 10/10 checks with the execution half SKIP, which is NOT
  the part being done. Next step unchanged: run it on a Linux runner (the command under Done
  when). This doc is not deleted until that run passes.
