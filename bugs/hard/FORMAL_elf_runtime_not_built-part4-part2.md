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
- 2026-12-13 (branch `work/a20n217-formal-elf-runtime-not-built-p`, at master base
  `b829ed3ea` where HEAD == master; planning-grade reconciliation, doc stays open,
  nothing code-changed): the test this part names has landed on master via the
  sibling `part4-part2-part2` chain; the sole remainder of this part is its Linux
  execution run, exactly as the umbrella
  (`bugs/hard/FORMAL_elf_runtime_not_built.md`, reconciled 2026-12-13) records for
  the whole family. The Done-when is NOT met: no Linux run was observed here.
  - Ancestor-checked against master this round (`git merge-base --is-ancestor`,
    all YES): prerequisites `704e9d578` (ELF runtime manifest) and `f240fbe91`
    (runtime offered on the ELF link line); build-and-bind test `37647af49`;
    run harness `6f3f0f0af` (first add of `test_formal_elf_runtime_run.py`),
    `612a70bd3` (congruent PT_LOADs), `549142359` (startup stub exits via
    `exit_group`), `0407006ea` / `e2263d592` (DT_NEEDED writer), `1eb6ebdf7`
    (gnu-hash manifest read), `e78b63a2a` (computed case in the table-driven
    harness), and `182972f06` (stub-exit pin aligned to the `exit_group` tail;
    the duplicate `701fd12d1` is NOT an ancestor and is ignored). The run test
    on master is the table-driven harness: literal `mojo_strlen("hello")` and
    computed `scale("hello") = mojo_strlen(s) * 2 + 1` cases.
  - One Acceptance wording is superseded by measurement and must not be "fixed"
    back: the expected value is read from the case's Python twin PRINTING its
    value (literal 5, computed 11), not from `python3 fire.py run` -- measured
    in the harness docstring (`test_formal_elf_runtime_run.py`): `fire.py run`
    rejects `mojo_strlen` ("use of unknown declaration") and its exit code
    never carries `main`'s return value.
  - Measured this round on this darwin/arm64 worker under
    `python3 tools/memslot.py --gb 8 --label formal-elf-run` (execution halves
    SKIP on darwin and are never claimed as pass):
    `test_formal_elf_runtime_run.py` `10/10 checks passed` exit 0 (execution
    half SKIP: `host container is 'macho', not ELF`);
    `test_formal_elf_runtime_bind.py` SKIP `0/0 checks passed` exit 0;
    `test_formal_elf_needed_roundtrip.py` `49/49`;
    `test_formal_elf_exit_status.py` `47/47`;
    `test_formal_elf_runtime_bind_wiring.py` `9/9`;
    `test_formal_runtime_manifest_elf.py` 8/8 (`PASS=8 FAIL=0`).
    No Linux avenue exists on this worker: Darwin arm64, and no
    docker/podman/colima/orb/qemu/ld.lld/`x86_64-linux-gnu-gcc` on PATH and no
    `~/.lima`. The cross-host refusal is deliberate, not a stray guard:
    `formal/build.py::_runtime_library_for` (`:22635`) offers nothing on a
    cross-host ask (`fmt != default_format(arch)`) and
    `_audit_link_line_containers` (`:1300`) refuses a wrong-container library,
    so the fix is not to delete that early return -- the ELF runtime is built
    in the target (Linux) container and that needs a Linux host. All five ELF
    suite registrations are present on master (`tools/suite.py`:
    `formal-elf-runtime-bind-wiring`, `formal-elf-exit-status`,
    `formal-elf-needed-roundtrip`, `formal-elf-runtime-bind`,
    `formal-elf-runtime-run`). No compiled-path files were touched, so no
    stdlib compile was owed.
  - Exact remaining step, on a Linux x86_64 host with a working `gcc`/`g++`
    (prefer x86_64 -- the arm64 entry-returns-to-kernel half is not on master,
    per the umbrella's arm64 caveat; do not target arm64 for the run test):
    1. `python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py`
       must exit 0 printing `5/5 checks passed` (also closes the sibling bind
       leaf under the part4-part1 subtree; coordinate that deletion with this
       run, do not pre-delete here).
    2. `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`
       must exit 0 with its printed `N/N checks passed` including the execution
       checks and no execution-half SKIP line (literal exits 5, computed exits
       11, loader does not fail with a missing-library error, `DT_NEEDED` /
       `DT_RUNPATH` / `PT_INTERP` read back from the file). Record host
       (`uname -srm`), exact command and the full output tail in the landing
       commit. Only then is this part done.
    3. If red, fix the stage the evidence names, never the audit or the oracle
       (line numbers verified at master base `b829ed3ea`):
       A -- runtime build: `runtime_library` (`formal/build.py:22433`) ->
       `runtime_dylib` (`build_stdlib_dylib.py:2710`), `_dylink` (`:2644`).
       B -- manifest: `runtime_manifest` (`formal/build.py:22384`) ->
       `elf_dylib_exports` (`formal/elf.py:849`).
       C -- selection/audit: `_runtime_library_for` (`formal/build.py:22635`,
       same `fmt` gate) fed by `_runtime_word_calls` (`:22481`);
       `_audit_link_line_containers` (`:1300`) refuses a wrong-container
       library -- fix the stage that handed it over.
       D -- image the loader reads: `build_elf` (`formal/elf.py:622`),
       `elf_needed` (`:1087`), read back by `dt_needed_names` (`:1133`),
       `dt_runpath_names` (`:1146`), `elf_interp_name` (`:1161`); if the loader
       refuses the image, `readelf -l` on the produced file first, then the
       x86-64 stub exit tail against `test_formal_elf_exit_status.py`'s pin.
  - Deletion-cascade position: this doc is `part4-part2`. In deletion order the
    surviving descendants below it are the literal leaf
    `bugs/FORMAL_elf_runtime_not_built-part4-part2-part2-part1.md`, then the
    computed parent `bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md`
    with its `...-part1` (computed Linux run), `...-part2` (contingency: exec
    refusal) and `...-part3` (contingency: wrong exit value) children (the two
    contingency docs are void and are deleted, not worked, if the first Linux
    run is green; if red they activate per their own Acceptance), then
    `bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2.md`, then THIS
    doc, then `bugs/hard/FORMAL_elf_runtime_not_built-part4.md` only once its
    part1 subtree is also gone; the umbrella doc is deleted last overall, in
    the commit that deletes the last surviving descendant. When the Linux
    command in step 2 passes: delete those leaves and each parent as it empties
    in that same commit, with `python3 tools/dangling_doc_refs.py --ratchet`
    clean (zero new citations) and `python3 tools/formal_doc_index.py --write`
    if any deleted doc is indexed. Do not hand-edit `bugs/OPEN_WORK.md` (the
    landing index regenerates it) and do not delete the umbrella or any
    sibling doc from this part's commit alone.
- 2026-12-14 (branch `work/a20n290-formal-elf-runtime-not-built-p`, at master
  base `95d583e9f` where HEAD == master; short refresh, doc stays open,
  nothing code-changed): the Linux Stage-A `-Wl,-U` blocker recorded
  host-independently by the sibling bind chain is fixed on master --
  `aa4223885` (`_dylink` speaks GNU `--undefined` off Darwin; ld64 `-U`
  stays Darwin-only) landed via `d62b10b67`. Ancestor-checked this round
  (`git merge-base --is-ancestor`, all YES): the a20n217 list above plus
  `aa4223885` and `d62b10b67`. Measured this round on this darwin/arm64
  worker under `python3 tools/memslot.py --gb 8 --label formal-elf-run`
  (execution halves SKIP on darwin and are never claimed as pass):
  `test_formal_elf_runtime_run.py` `11/11 checks passed` exit 0 (execution
  half SKIP: `host container is 'macho', not ELF`);
  `test_formal_elf_runtime_bind.py` SKIP `0/0 checks passed` exit 0;
  `test_formal_elf_needed_roundtrip.py` `142/142`;
  `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`;
  `test_formal_runtime_manifest_elf.py` 8/8 (`PASS=8 FAIL=0`);
  `test_formal_elf_dylink_command.py` `38/38` (the `-U`-fix pin).
  No Linux avenue on this worker (Darwin arm64; no docker/podman/colima/
  orb/qemu/`ld.lld`/`x86_64-linux-gnu-gcc` on PATH, no `~/.lima`).
  Sole remainder is unchanged in kind: the real Linux bind + execution
  run (steps 1-2 above, exact commands and counts there). The `-U`
  unblock removes the known Stage-A link-flag rejection in principle;
  the pin above is host-independent argv evidence, not an observed
  Linux Stage-A bind, so Done-when is still NOT met and this doc is
  kept. No compiled-path files were touched, so no stdlib compile was
  owed.
- 2026-12-14 (branch `work/a20n317-formal-elf-runtime-not-built-p`, HEAD
  `ac74d2cc4`, ancestor of master `991f634a8`; short refresh, doc stays
  open, nothing code-changed): ancestor-checked against master this
  round (`git merge-base --is-ancestor`, all YES) -- the a20n290 list
  plus the a20n263 landing `d62b10b67` carrying `aa4223885` (GNU
  `--undefined` off Darwin). Since the round-2 base `95d583e9f` the
  only elf-adjacent change on master is in `build_stdlib_dylib.py`
  (generic-instance registration emission; no `_dylink` /
  undefined-flag lines), and `formal/build.py` / `formal/elf.py` are
  untouched. Measured this round on this darwin/arm64 worker under
  `python3 tools/memslot.py --gb 8 --label formal-elf-run` (execution
  halves SKIP on darwin and are never claimed as pass):
  `test_formal_elf_runtime_run.py` `11/11 checks passed` exit 0
  (execution half SKIP: `host container is 'macho', not ELF`);
  `test_formal_elf_runtime_bind.py` SKIP `0/0 checks passed` exit 0;
  `test_formal_elf_needed_roundtrip.py` `142/142`;
  `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`;
  `test_formal_runtime_manifest_elf.py` 8/8 (`PASS=8 FAIL=0`);
  `test_formal_elf_dylink_command.py` `38/38`. No Linux avenue on
  this worker (Darwin arm64; no docker/podman/colima/orb/qemu/
  `ld.lld`/`x86_64-linux-gnu-gcc` on PATH, no `~/.lima`). Sole
  remainder is unchanged: the real Linux bind + execution run
  (steps 1-2 above); Done-when is still NOT met and this doc is
  kept. No compiled-path files were touched, so no stdlib compile
  was owed.
- 2026-12-14 (branch `work/a20n337-formal-elf-runtime-not-built-p`, HEAD
  `a068ddad1` where HEAD == master; short refresh, doc stays open,
  nothing code-changed): ancestor-checked against master this round
  (`git merge-base --is-ancestor`, all YES) -- the a20n317 list,
  including `aa4223885` and `d62b10b67` (GNU `--undefined` off Darwin).
  Since the round-3 master `991f634a8`, no commit on master touches
  `formal/build.py`, `formal/elf.py`, `build_stdlib_dylib.py`, or any
  of the named ELF tests below (filtered log and diff both empty).
  Measured this round on this darwin/arm64 worker under
  `python3 tools/memslot.py --gb 8 --label formal-elf-run` (execution
  halves SKIP on darwin and are never claimed as pass), counts
  identical to round 3: `test_formal_elf_runtime_run.py` `11/11
  checks passed` exit 0 (execution half SKIP: `host container is
  'macho', not ELF`);
  `test_formal_elf_runtime_bind.py` SKIP `0/0 checks passed` exit 0;
  `test_formal_elf_needed_roundtrip.py` `142/142`;
  `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`;
  `test_formal_runtime_manifest_elf.py` 8/8 (`PASS=8 FAIL=0`);
  `test_formal_elf_dylink_command.py` `38/38`. No Linux avenue on
  this worker (Darwin arm64; no docker/podman/colima/orb/qemu/
  `ld.lld`/`x86_64-linux-gnu-gcc` on PATH, no `~/.lima`).
  `python3 tools/dangling_doc_refs.py --ratchet` exits 0 (zero new).
  Sole remainder is unchanged: the real Linux bind + execution run
  (steps 1-2 above); Done-when is still NOT met and this doc is
  kept. No compiled-path files were touched, so no stdlib compile
  was owed.
- 2026-12-14 (branch `work/a20n373-formal-elf-runtime-not-built-p`, HEAD
  `d4edfde03` where HEAD == master; short refresh, doc stays open,
  nothing code-changed): ancestor-checked against master this round
  (`git merge-base --is-ancestor`, all YES) -- the a20n337 list,
  including `aa4223885` and `d62b10b67` (GNU `--undefined` off Darwin).
  Since the round-4 master `a068ddad1`, `formal/elf.py` and the named
  ELF tests below are untouched, `formal/build.py` carries only a
  docstring census-count change, and the `build_stdlib_dylib.py`
  diff has no `_dylink` lines. Measured this round on this
  darwin/arm64 worker under
  `python3 tools/memslot.py --gb 8 --label formal-elf-run` (execution
  halves SKIP on darwin and are never claimed as pass), counts
  identical to round 4: `test_formal_elf_runtime_run.py` `11/11
  checks passed` exit 0 (execution half SKIP: `host container is
  'macho', not ELF`);
  `test_formal_elf_runtime_bind.py` SKIP `0/0 checks passed` exit 0;
  `test_formal_elf_needed_roundtrip.py` `142/142`;
  `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`;
  `test_formal_runtime_manifest_elf.py` 8/8 (`PASS=8 FAIL=0`);
  `test_formal_elf_dylink_command.py` `38/38`. No Linux avenue on
  this worker (Darwin arm64; no docker/podman/colima/orb/qemu/
  `ld.lld`/`x86_64-linux-gnu-gcc` on PATH, no `~/.lima`).
  `python3 tools/dangling_doc_refs.py --ratchet` exits 0 (zero new).
  Sole remainder is unchanged: the real Linux bind + execution run
  (steps 1-2 above); Done-when is still NOT met and this doc is
  kept. No compiled-path files were touched, so no stdlib compile
  was owed.
