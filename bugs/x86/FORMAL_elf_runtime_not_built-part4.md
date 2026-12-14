SPLIT: FORMAL_elf_runtime_not_built-part4-part1, FORMAL_elf_runtime_not_built-part4-part2

# FORMAL ELF: a word-shaped runtime call builds, binds and runs as an ELF image

Part 4 of bugs/x86/FORMAL_elf_runtime_not_built.md (see its SPLIT line).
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
- 2026-12-13 (branch `work/a20n220-formal-elf-runtime-not-built-p`;
  planning-grade reconciliation, doc stays open, nothing code-changed):
  the part2/part3 blockers above are gone and, with the umbrella
  (`FORMAL_elf_runtime_not_built.md`, reconciled 2026-12-13), the sole
  family remainder is Linux execution of two tests already landed.
  No darwin run closes any of it; a SKIP below is never a pass.

  ### Landed on this branch's HEAD (ancestor-checked this round)

  `git merge-base --is-ancestor <h> HEAD` is YES for part1 `c74d0e1ce`,
  part2 `704e9d578`, part3 `f240fbe91`, the build-and-bind test
  `37647af49` (`test_formal_elf_runtime_bind.py`), the `DT_NEEDED`
  fixes `0407006ea`/`e2263d592`, the gnu-hash manifest read `1eb6ebdf7`,
  the exit-status convention `549142359`, and the lane-B
  loader/execution consolidation `6f3f0f0af`, `612a70bd3`, `e78b63a2a`,
  `cf71ff758`, `182972f06`. The toolchain decision is therefore taken,
  as the umbrella records: host toolchain, host container, no cross
  compile (`runtime_library`, `formal/build.py:22433`, gate
  `fmt != default_format(arch)` at `:22472`; `_runtime_library_for`,
  `:22635`, same gate at `:22660`; no `DEBUG _runtime_library_for:`
  lines remain). The Done-when file itself has landed, but split in
  two: `test_formal_elf_runtime_bind.py` proves only build/bind/
  `DT_NEEDED` (5 checks on Linux), and execution lives in
  `test_formal_elf_runtime_run.py`. Its oracle is the Python twin
  printing its value (literal `len("hello")` = 5, computed
  `scale("hello")` = 11), not `fire.py run` — measured in that
  harness: `fire.py run` rejects `mojo_strlen` and its exit code never
  carries `main`'s return value, so this doc's original
  "interpreter's exit code" wording is superseded by the landed
  harness. Do not "fix" the oracle back.

  ### Measured this round (darwin/arm64, no Linux avenue)

  Host rechecked: `Darwin arm64`; no docker/podman/colima/lima/
  qemu-x86_64/`ld.lld`/x86_64 ELF cross-gcc on PATH and no lima home.
  Under `tools/memslot.py --gb 8` (peaks 0.0–0.1 GB, all exit 0):
  `test_formal_elf_runtime_bind.py` SKIP `0/0`;
  `test_formal_elf_runtime_run.py` `10/10` (execution half SKIP);
  `test_formal_elf_needed_roundtrip.py` `49/49`;
  `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`;
  `test_formal_runtime_manifest_elf.py` 8/8. All five ELF suite
  registrations are present (`tools/suite.py:4542-4561`). No
  compiled-path files were touched, so no stdlib compile was owed.

  ### Exact remaining steps (Linux runner, in order)

  1. Bind (any Linux host with working `gcc`/`g++`; the test asks for
     the host's normalized arch, so it is arch-agnostic):
     `python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py`
     must exit 0 printing `5/5 checks passed`. Then delete leaf
     `bugs/x86/FORMAL_elf_runtime_not_built-part4-part1-part3-part3.md`
     and each parent as it empties (`...-part4-part1-part3`,
     `...-part4-part1`) in that commit, with
     `python3 tools/dangling_doc_refs.py --ratchet` clean (zero new).
  2. Execution (prefer an x86_64 Linux host; umbrella arm64 caveat:
     the arm64 entry-returns-to-kernel draft is unmerged at
     `2229b73b5` with a competing draft at `2c4363577` — dedupe, do
     not merge both, and do not target arm64 for this step):
     `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`
     must exit 0 with its printed `N/N checks passed` *including* the
     execution checks: no loader load-error and no exit 127, literal
     image exits 5, computed image exits 11, and `DT_NEEDED` already
     read back from the file. Then delete the discharged leaves
     (`bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2-part1.md`
     literal, `bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part1.md`
     computed) and, if the passing run triggered neither contingency,
     its siblings `...-part2-part2-part2-part2.md` (exec refusal) and
     `...-part3.md` (wrong value); then each intermediate parent as
     it empties (`...-part4-part2-part2-part2`, `...-part2-part2`,
     `...-part4-part2`) — and this part4 doc — in
     that same commit, ratchet clean,
     `python3 tools/formal_doc_index.py --write` if any deleted doc
     is indexed.
  3. Deletion-cascade position of this doc: last-but-one. It is
     deleted in the step-2 commit, only once the part1 chain has
     emptied in step 1 and the part2 chain in step 2; the umbrella is
     deleted only when no descendant survives anywhere (the same
     commit if this cascade was the last of it, otherwise after the
     last survivor), never before. Do not regen `bugs/OPEN_WORK.md`
     by hand.
  4. If a run fails, fix the named stage, never the audit or the
     oracle: A — runtime build: `runtime_library`
     (`formal/build.py:22433`) -> `runtime_dylib`
     (`build_stdlib_dylib.py:2710`), `_dylink` (`:2644`);
     B — manifest: `runtime_manifest` (`formal/build.py:22384`) ->
     `elf_dylib_exports` (`formal/elf.py:849`);
     C — selection/audit: `_runtime_library_for`
     (`formal/build.py:22635`) fed by `_runtime_word_calls` (`:22481`);
     `_audit_link_line_containers` (`:1300`) refuses a wrong-container
     library — fix the stage that handed it over; D — `DT_NEEDED` in
     the file: `build_elf` (`formal/elf.py:622`), `elf_needed`
     (`:1087`), read back by `dt_needed_names` (`:1133`); on loader
     refusal, `readelf -l` the produced file first (segment table),
     then the x86-64 stub in `formal/x86_64_codegen.py`. A step-2
     exec refusal activates the `...-part2-part2-part2-part2`
     contingency doc; a run reaching `main` with a wrong value
     activates `...-part3` — do not work them speculatively.
- 2026-12-14 (branch `work/a20n311-formal-elf-runtime-not-built-p`;
  round-2 refresh at HEAD `027e81546`, master `fd2aa7d34`, doc kept):
  sole remainder is still Linux execution (and the Linux bind run);
  no darwin result below closes any of it. Ancestor-checked vs master:
  every hash in the 2026-12-13 entry above is still an ancestor of
  master, including the Linux Stage-A `-U` fix `aa4223885` and its
  landing `d62b10b67` (both also ancestors of HEAD); HEAD is itself an
  ancestor of master and the HEAD..master diff is doc-only (no code,
  not this doc), so the runs below are master-code runs. Host rechecked:
  `Darwin arm64`, no docker/podman/colima/lima/qemu-x86_64/`ld.lld`/
  x86_64 cross-gcc and no lima home. Under `tools/memslot.py --gb 8`
  (peaks 0.0-0.1 GB, all exit 0): `test_formal_elf_runtime_bind.py`
  SKIP `0/0` (honest, never a pass); `test_formal_elf_runtime_run.py`
  `11/11` (execution half SKIP); `test_formal_elf_needed_roundtrip.py`
  `142/142`; `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`;
  `test_formal_runtime_manifest_elf.py` 8/8;
  `test_formal_elf_dylink_command.py` `38/38`. Doc-only round, no
  compiled-path files touched. Exact Linux steps unchanged from the
  2026-12-13 entry above.
- 2026-12-14 (branch `work/a20n323-formal-elf-runtime-not-built-p`;
  round-3 refresh at HEAD `7ffaeba1e`, master `0989ef6a0`, doc kept):
  sole remainder is still Linux execution (and the Linux bind run);
  no darwin result below closes any of it. Ancestor-checked vs master:
  every hash in the 2026-12-13 entry above is still an ancestor of
  master and HEAD, including the Linux Stage-A `-U` fix `aa4223885`
  and its landing `d62b10b67`, plus round-2 `027e81546`/`fd2aa7d34`;
  HEAD is itself an ancestor of master and HEAD..master is now
  2 commits touching one sibling doc only (no code, not this doc),
  so the runs below are master-code runs. Host rechecked:
  `Darwin arm64`, no docker/podman/colima/lima/qemu-x86_64/`ld.lld`/
  x86_64 cross-gcc and no lima home; `runtime_library`/`_runtime_library_for`
  gates unchanged at `formal/build.py:22472`/`:22660`, no
  `DEBUG _runtime_library_for:` lines, ELF suite registrations now
  at `tools/suite.py:4591-4612`. Under `tools/memslot.py --gb 8`
  (peaks 0.0-0.1 GB, all exit 0): `test_formal_elf_runtime_bind.py`
  SKIP `0/0` (honest, never a pass); `test_formal_elf_runtime_run.py`
  `11/11` (execution half SKIP); `test_formal_elf_needed_roundtrip.py`
  `142/142`; `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`;
  `test_formal_runtime_manifest_elf.py` 8/8;
  `test_formal_elf_dylink_command.py` `38/38`. Doc-only round, no
  compiled-path files touched. Exact Linux steps unchanged from the
  2026-12-13 entry above.
- 2026-12-14 (branch `work/a20n342-formal-elf-runtime-not-built-p`;
  round-4 refresh at HEAD/master `d910bd101`, doc kept):
  sole remainder is still Linux execution (and the Linux bind run);
  no darwin result below closes any of it. Ancestor-checked vs master:
  every hash in the 2026-12-13 entry above is still an ancestor of
  master, including the Linux Stage-A `-U` fix `aa4223885` and its
  landing `d62b10b67`, plus round-2 `027e81546`/`fd2aa7d34` and
  round-3 `7ffaeba1e`/`0989ef6a0`; HEAD is master itself (zero diff),
  and the formal paths (`formal/`, `tools/suite.py`, the named tests
  below) are unchanged since round-3 master `0989ef6a0`, so the runs
  below are at the code state already measured in round 3. Host
  rechecked: `Darwin arm64`, no docker/podman/colima/lima/qemu-x86_64/
  `ld.lld`/x86_64 cross-gcc and no lima home. Under
  `tools/memslot.py --gb 8` (peaks 0.0-0.1 GB, all exit 0):
  `test_formal_elf_runtime_bind.py` SKIP `0/0` (honest, never a pass);
  `test_formal_elf_runtime_run.py` `11/11` (execution half SKIP);
  `test_formal_elf_needed_roundtrip.py` `142/142`;
  `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`;
  `test_formal_runtime_manifest_elf.py` 8/8;
  `test_formal_elf_dylink_command.py` `38/38`. Doc-only round, no
  compiled-path files touched. Exact Linux steps unchanged from the
  2026-12-13 entry above.
- 2026-12-14 (branch `work/a20n375-formal-elf-runtime-not-built-p`;
  round-6 refresh at HEAD/master `70ef75266`, doc kept): sole
  remainder is still Linux execution (and the Linux bind run); no
  darwin result below closes any of it. Ancestor-checked vs master:
  every hash in the 2026-12-13 entry above is still an ancestor of
  master and HEAD, including the Linux Stage-A `-U` fix `aa4223885`
  and its landing `d62b10b67`, round-2 `027e81546`/`fd2aa7d34`,
  round-3 `7ffaeba1e`/`0989ef6a0`, round-4 `d910bd101`, and the
  sibling round-5 landing `9ced40c0c`; HEAD is master itself (zero
  diff). New since round-4 master `d910bd101`: the named tests and
  `formal/elf.py` are unchanged, `formal/build.py` carries only a
  docstring census-count change in `_runtime_library_for`, and
  `tools/suite.py` only drops an unrelated marker (ELF registrations
  still at `:4590-4612`, gates still at `formal/build.py:22472`/
  `:22660`, no `DEBUG _runtime_library_for:` lines). Host rechecked:
  `Darwin arm64`, no docker/podman/colima/lima/qemu-x86_64/`ld.lld`/
  x86_64 cross-gcc and no lima home. Under
  `tools/memslot.py --gb 8` (peaks 0.0-0.1 GB, all exit 0):
  `test_formal_elf_runtime_bind.py` SKIP `0/0` (honest, never a pass);
  `test_formal_elf_runtime_run.py` `11/11` (execution half SKIP);
  `test_formal_elf_needed_roundtrip.py` `142/142`;
  `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`;
  `test_formal_runtime_manifest_elf.py` 8/8;
  `test_formal_elf_dylink_command.py` `38/38`.
  `python3 tools/dangling_doc_refs.py --ratchet` exits 0 (zero new).
  Doc-only round, no compiled-path files touched. Exact Linux steps
  unchanged from the 2026-12-13 entry above.
- 2026-12-14 (branch `work/a20n375-formal-elf-runtime-not-built-p`;
  wrap-up at HEAD `d1c889abb`, doc kept): nothing beyond the round-6
  entry above is mid-flight on this branch, and no new probes,
  rebuilds or tests were run for this wrap-up (the round-6 results
  above stand as measured). Owner reorg `1863d6031` (ancestor of
  master, not of this branch HEAD): this doc family moves to
  `bugs/x86/` at parent landing; the parent lands this commit and
  moves the doc. Sole remainder unchanged: the Linux bind +
  execution run (steps 1-2 above).
