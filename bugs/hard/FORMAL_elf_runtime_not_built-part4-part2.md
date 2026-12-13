SPLIT: the exit-status-convention part (landed as `test_formal_elf_exit_status.py`: the ELF startup stub ends in `exit_group` fed from the entry function's return register), FORMAL_elf_runtime_not_built-part4-part2-part2

# FORMAL ELF: an ELF image with a runtime call executes and exits with the interpreter's value

Part 2 of bugs/hard/FORMAL_elf_runtime_not_built-part4.md (which carries the SPLIT line).
Depends on bugs/hard/FORMAL_elf_runtime_not_built-part4-part1.md (the build and bind of the same program).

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
- 2026-12-10 (worker bug-formal-elf-runtime-not-built-part4-p-2): BLOCKED, planning output, nothing code-changed.
  - Measured: the part2/part3 prerequisites are on master (`704e9d578` runtime export manifest,
    `f240fbe91` runtime library on the ELF link line). The cross-host refusal is still in place:
    `formal/build.py::_runtime_library_for` returns `[], []` when `fmt != default_format(arch)`
    (~line 22462), and `runtime_dylib`'s caller returns `None` on the same test (~line 22322).
    On this darwin/arm64 host, `compile_formal(..., fmt="elf")` therefore never produces an image.
  - Host check: no `docker`, `podman`, `colima`, `orb`, `qemu-x86_64`, `ld.lld` or
    `x86_64-linux-gnu-gcc` on PATH. No Linux runner is reachable from this worktree, so the
    Done-when run (`test_formal_elf_runtime_bind.py`, then this doc's `test_formal_elf_runtime_run.py`)
    cannot exit 0 here. A darwin-only skip is not the part being done.
  - Ownership: the build-and-bind half is `bugs/hard/FORMAL_elf_runtime_not_built-part4-part1.md`, claimed by
    another worker (`bug:FORMAL_elf_runtime_not_built-part4-part1`). This part consumes its output
    (a built ELF image) and cannot start before part1 lands.
  - Next step, in order: (1) part1 lands on a Linux runner, so an ELF image exists and the bind audit
    reports the runtime symbols bound; (2) on that Linux host, add `test_formal_elf_runtime_run.py`:
    build the word-shaped `mojo_*` helper program with `compile_formal(..., fmt="elf")`, read `DT_NEEDED`
    via `formal/elf.py::_dyn_entries`, execute the image, and compare its exit code with
    `python3 fire.py run` on the same source; (3) run
    `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`
    on Linux; (4) only if that run exits 0 and the exit code matches the interpreter, `git rm` this doc
    and run `python3 tools/dangling_doc_refs.py --ratchet`. Any runtime-ABI or return-value fix that step (2)
    exposes belongs in `formal/build.py` or `formal/elf.py` and is covered by that same test.
- 2026-12-10 (worker bug-formal-elf-runtime-not-built-part4-p-4): BLOCKED again, nothing code-changed.
  - Re-checked on master `0b5dfae2f`: part1 (`test_formal_elf_runtime_bind.py`) has not landed; its doc is still
    claimed by `bug:FORMAL_elf_runtime_not_built-part4-part1`. No `test_formal_elf_runtime_*.py` exists.
  - Host: still no `docker`, `podman`, `colima`, `orb`, `qemu-x86_64`, `ld.lld`, `x86_64-linux-gnu-gcc`.
  - The refusal in `formal/build.py::_runtime_library_for` (~line 22462) is deliberate, not a stray guard: its
    comment says a host-container optional unit must not go on the other container's link line
    (`_audit_link_line_containers` refuses that). So the fix is not to delete the `fmt != default_format(arch)`
    early return. The ELF runtime must be built in the target (Linux) container, and that build needs a Linux host.
  - Next step is unchanged: after part1 lands, run steps (2)-(4) above on a Linux runner.
