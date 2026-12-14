SPLIT: FORMAL_elf_runtime_not_built-part4-part2-part2-part1, FORMAL_elf_runtime_not_built-part4-part2-part2-part2

# FORMAL ELF: a word-shaped mojo_* helper ELF image runs and exits with the interpreter's value (Linux runner only)

Part 2 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2.md (see its SPLIT line).
Depends on the exit-status convention (pinned by `test_formal_elf_exit_status.py`) and on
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
- 2026-12-13 (branch `work/a20n201-formal-elf-runtime-not-built-p`; planning-grade reconciliation,
  doc stays open, nothing code-changed): step (1) and the harness half of step (2) have landed;
  the sole remainder in this subtree is the Linux execution run. This entry reconciles landed vs
  remaining so the Linux round executes without re-deriving anything, per the umbrella doc's
  cascade (`bugs/hard/FORMAL_elf_runtime_not_built.md`, reconciled 2026-12-13): leaf deletion
  only after the Linux run is green, then each parent as it empties, the umbrella last overall.

  Ancestor check this round: HEAD `08b2b553b` is an ancestor of `master` (`964904cf3` at check
  time), and every commit below is an ancestor of HEAD, hence of master (`git merge-base
  --is-ancestor`): prerequisites `c74d0e1ce` (ELF `arches_of`), `704e9d578` (ELF runtime
  manifest), `f240fbe91` (runtime offered on the ELF link line; the toolchain decision — host
  toolchain builds the host container, no container image, cross-host refused by design in
  `formal/build.py::_audit_link_line_containers`); build-and-bind test `37647af49`; `DT_NEEDED`
  writer fixes `0407006ea`, `e2263d592`, gnu-hash manifest read `1eb6ebdf7`, exit-status
  convention `549142359`; lane-B consolidation `6f3f0f0af` (PT_INTERP + DT_RUNPATH, harness v1),
  `612a70bd3` (congruent PT_LOADs), `e78b63a2a` (table-driven harness: literal + computed
  `scale` cases), `cf71ff758` (elf.py docstring), `182972f06` (stub-exit pin aligned to the
  `exit_group` tail); unpark of the computed-case doc `f27e9f7cd`. All five ELF suite
  registrations (`formal-elf-runtime-bind-wiring`, `formal-elf-exit-status`,
  `formal-elf-needed-roundtrip`, `formal-elf-runtime-bind`, `formal-elf-runtime-run`) are
  present. One Acceptance wording is superseded by measurement and must not be "fixed" back:
  the oracle is the case's Python twin PRINTING its value (literal 5, computed 11), not
  `python3 fire.py run` — measured (harness docstring in `test_formal_elf_runtime_run.py`):
  `fire.py run` rejects `mojo_strlen` and its exit code never carries `main`'s return.

  Measured this round (darwin/arm64, under `tools/memslot.py --gb 8`; no Linux avenue
  rechecked: no docker/podman/colima/lima/qemu binary on PATH, no `~/.lima` — execution halves
  SKIP on darwin and are never claimed as pass): `test_formal_elf_runtime_run.py` `10/10` exit 0
  (execution half SKIP); `test_formal_elf_runtime_bind.py` SKIP `0/0` exit 0;
  `test_formal_elf_needed_roundtrip.py` `49/49`; `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`; `test_formal_runtime_manifest_elf.py` 8/8.
  No compiled-path files were touched, so no stdlib compile was owed.

  Still open in this subtree, in deletion order: the literal leaf
  `bugs/FORMAL_elf_runtime_not_built-part4-part2-part2-part1.md`; the computed parent
  `bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md` with its own split —
  `...-part2-part2-part2-part1.md` (the computed Linux run), `...-part2-part2-part2-part2.md`
  (contingency: exec refusal at the segment table), `...-part2-part2-part2-part3.md`
  (contingency: wrong exit value in return handling) — then this doc, then
  `bugs/hard/FORMAL_elf_runtime_not_built-part4-part2.md`, then
  `bugs/hard/FORMAL_elf_runtime_not_built-part4.md` only once its part1 subtree is also gone;
  the umbrella doc is deleted last overall, in the commit that deletes the last surviving
  descendant of the whole family.

  Exact remaining steps (Linux x86_64 host with working `gcc`/`g++`; do not target arm64 —
  the arm64 entry-returns-to-kernel half is not on master, per the umbrella's arm64 caveat):
  1. `python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py`
     must exit 0 printing `5/5 checks passed` (also closes the sibling bind leaf under the
     part4-part1 subtree; coordinate that deletion with this run, do not pre-delete here).
  2. `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`
     must exit 0 with its printed `N/N checks passed` including the execution checks (no
     execution-half SKIP line; literal exits 5, computed exits 11; loader does not fail;
     `DT_NEEDED`/`DT_RUNPATH`/`PT_INTERP` read back from the file). Record host (`uname -srm`),
     exact command and the full output tail in the landing commit.
  3. Only then, same commit: delete the leaves above (the two contingency docs are void and
     are deleted, not worked, if the first Linux run is green; if it is red they activate per
     their own Acceptance), then each parent as it empties (this doc included), run
     `python3 tools/dangling_doc_refs.py --ratchet` until clean, and
     `python3 tools/formal_doc_index.py --write` if any deleted doc is indexed. Do not
     regenerate `bugs/OPEN_WORK.md` by hand; the landing index regenerates it.
  4. If red, fix the stage the evidence names, never the audit or the oracle: exec refusal ->
     `readelf -l` on the produced image, then `formal/elf.py::_layout`/`_assemble`, then
     `formal/build.py` runpath threading (`_elf_runpath_dirs`); wrong exit value -> the
     startup-stub exit tail against `test_formal_elf_exit_status.py`'s pin
     (`formal/x86_64_codegen.py`), then the `mojo_strlen` call ABI/GOT binding in
     `formal/build.py`/`formal/elf.py` (`runtime_library`, `_runtime_library_for`,
     `runtime_manifest`, `elf_dylib_exports`, `build_elf`, `elf_needed`, `dt_needed_names`);
     missing-library loader failure -> `DT_NEEDED`/`DT_RUNPATH` read back from the file
     first. The expected value stays the Python twin's printed output.
- 2026-12-13 (branch `work/a20n239-formal-elf-runtime-not-built-p`; planning round, doc stays
  open, nothing code-changed): sole remainder re-confirmed as the Linux execution run only;
  a darwin SKIP is never claimed as the Done-when pass. HEAD `42e3e1ac2` equals `master` at
  check time (`git merge-base --is-ancestor` both ways), and every prerequisite below is an
  ancestor of HEAD, hence of master: `c74d0e1ce`, `704e9d578`, `f240fbe91`, `37647af49`,
  `0407006ea`, `e2263d592`, `1eb6ebdf7`, `549142359`, `6f3f0f0af`, `612a70bd3`, `e78b63a2a`,
  `cf71ff758`, `182972f06`, `f27e9f7cd` (plus `08b2b553b`/`964904cf3` cited by the prior entry).
  All five suite registrations are present (`formal-elf-runtime-bind-wiring`,
  `formal-elf-exit-status`, `formal-elf-needed-roundtrip`, `formal-elf-runtime-bind`,
  `formal-elf-runtime-run`). Measured this round (darwin/arm64, `tools/memslot.py --gb 8`;
  no docker/podman/colima/lima/qemu binary on PATH, no `~/.lima`):
  `test_formal_elf_runtime_run.py` `10/10` exit 0 (execution half SKIP);
  `test_formal_elf_runtime_bind.py` SKIP `0/0` exit 0;
  `test_formal_elf_needed_roundtrip.py` `49/49`; `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`; `test_formal_runtime_manifest_elf.py` 8/8.
  Identical counts to the prior entry; no compiled-path files touched, so no stdlib compile owed.
  Cascade position, verified present this round, deletion order: literal leaf
  `bugs/FORMAL_elf_runtime_not_built-part4-part2-part2-part1.md`; computed parent
  `bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md` with its split under
  `bugs/` (not `bugs/hard/`): `...-part2-part2-part2-part1.md` (computed Linux run),
  `...-part2-part2-part2-part2.md` (contingency: exec refusal at the segment table),
  `...-part2-part2-part2-part3.md` (contingency: wrong exit value); then this doc; then
  `bugs/hard/FORMAL_elf_runtime_not_built-part4-part2.md`; then
  `bugs/hard/FORMAL_elf_runtime_not_built-part4.md` only once its part1 subtree is also gone;
  umbrella `bugs/hard/FORMAL_elf_runtime_not_built.md` last overall.
  Exact Linux steps (Linux x86_64 host with working `gcc`/`g++`, not arm64):
  1. `python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py`
     must exit 0 printing `5/5 checks passed` (also closes the sibling bind leaf under the
     part4-part1 subtree; coordinate that deletion with this run, do not pre-delete here).
  2. `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`
     must exit 0 with its printed `N/N checks passed` including the execution checks (no
     execution-half SKIP line; literal exits 5, computed exits 11; loader does not fail;
     `DT_NEEDED`/`DT_RUNPATH`/`PT_INTERP` read back from the file). Record host
     (`uname -srm`), exact command and the full output tail in the landing commit.
  3. Only then, same commit: delete the leaves above (the two contingency docs are void and
     are deleted, not worked, if the first Linux run is green; if red they activate per their
     own Acceptance), then each parent as it empties (this doc included), run
     `python3 tools/dangling_doc_refs.py --ratchet` until clean, and
     `python3 tools/formal_doc_index.py --write` if any deleted doc is indexed. Do not
     regenerate `bugs/OPEN_WORK.md` by hand; the landing index regenerates it.
  4. If red, fix the stage the evidence names, never the audit or the oracle: exec refusal ->
     `readelf -l` on the produced image, then `formal/elf.py::_layout`/`_assemble`, then
     `formal/build.py` runpath threading (`_elf_runpath_dirs`); wrong exit value -> the
     startup-stub exit tail against `test_formal_elf_exit_status.py`'s pin
     (`formal/x86_64_codegen.py`), then the `mojo_strlen` call ABI/GOT binding in
     `formal/build.py`/`formal/elf.py` (`runtime_library`, `_runtime_library_for`,
     `runtime_manifest`, `elf_dylib_exports`, `build_elf`, `elf_needed`, `dt_needed_names`);
     missing-library loader failure -> `DT_NEEDED`/`DT_RUNPATH` read back from the file
     first. The expected value stays the Python twin's printed output (literal 5, computed 11).
- 2026-12-14 (branch `work/a20n288-formal-elf-runtime-not-built-p`; round 2,
  doc stays open, nothing code-changed): the Linux Stage-A `-Wl,-U` blocker
  recorded after the prior entry is FIXED on master, so Linux execution is
  again the sole remainder in principle — still unobservable on this
  darwin/arm64 host and never claimed as done from a SKIP. HEAD `888f4d0bb`
  equals `master` at check time (`git merge-base --is-ancestor` both ways,
  0 commits either side), and the fix `aa4223885` (landed as `d62b10b67`,
  a20n263) is an ancestor of HEAD, as are all prerequisites cited above:
  `_dylink` now emits `-Wl,-U,<sym>` only on Darwin/ld64 and
  `-Wl,--undefined=<sym>` elsewhere, pinned by
  `test_formal_elf_dylink_command.py::test_force_undefined_follows_the_linker`
  (Linux exact argv with no `-U`-shaped token; Darwin unchanged). The
  sibling round-3 records `1cc151492`/`db83e7225` (a20n268, computed case)
  and `98c6ed0cc`/`72a82f290` (a20n279, wrong-exit contingency) likewise
  record the unblock for their docs; this subtree's cascade and deletion
  order are unchanged from the prior entry (all cascade docs still present,
  all five suite registrations still present, no pre-deletion here).
  Measured this round (darwin/arm64, `tools/memslot.py --gb 8`; no
  docker/podman/colima/lima/qemu binary on PATH, no `~/.lima`):
  `test_formal_elf_runtime_run.py` `11/11` exit 0 (execution half SKIP);
  `test_formal_elf_runtime_bind.py` SKIP `0/0` exit 0;
  `test_formal_elf_needed_roundtrip.py` `142/142`;
  `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`;
  `test_formal_runtime_manifest_elf.py` 8/8;
  `test_formal_elf_dylink_command.py` `38/38` (the `-U` pin above).
  Counts `11/11` and `142/142` supersede the prior entry's `10/10` and
  `49/49`. No compiled-path files touched, so no stdlib compile owed.
  The exact Linux steps and red-fix routing in the prior entry govern
  unchanged: bind `5/5` then the run command with no SKIP line on a Linux
  x86_64 host, and only then delete this subtree in cascade order.
- 2026-12-14 (branch `work/a20n318-formal-elf-runtime-not-built-p`; round 3,
  doc stays open, nothing code-changed): sole remainder remains the Linux
  execution run only; a darwin SKIP is never claimed as the Done-when pass.
  HEAD `2667b0117` equals `master` at check time (`git merge-base
  --is-ancestor` both ways, 0 commits either side). The Linux Stage-A
  `-Wl,-U` fix `aa4223885` (landed as `d62b10b67`) remains an ancestor of
  HEAD, as do all prerequisites cited above. All five suite registrations
  and every cascade doc from the prior entry are still present; no
  pre-deletion here. Measured this round (darwin/arm64, `tools/memslot.py
  --gb 8`; no docker/podman/colima/lima/qemu binary on PATH, no `~/.lima`):
  `test_formal_elf_runtime_run.py` `11/11` exit 0 (execution half SKIP);
  `test_formal_elf_runtime_bind.py` SKIP `0/0` exit 0;
  `test_formal_elf_needed_roundtrip.py` `142/142`;
  `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`;
  `test_formal_runtime_manifest_elf.py` 8/8;
  `test_formal_elf_dylink_command.py` `38/38`. Counts are identical to the
  prior entry; the only new facts are the HEAD/master hash above and this
  re-measurement at it. No compiled-path files touched, so no stdlib compile
  owed. The exact Linux steps and red-fix routing in the prior entry govern
  unchanged.
- 2026-12-14 (branch `work/a20n335-formal-elf-runtime-not-built-p`; round 4,
  doc stays open, nothing code-changed): sole remainder remains the Linux
  execution run only; a darwin SKIP is never claimed as the Done-when pass.
  HEAD `d957543ac` equals `master` at check time (`git merge-base
  --is-ancestor` both ways, 0 commits either side). The Linux Stage-A
  `-Wl,-U` fix `aa4223885` (landed as `d62b10b67`) remains an ancestor of
  HEAD, as do all prerequisites cited above. All five suite registrations
  and every cascade doc from the prior entry are still present; no
  pre-deletion here; `tools/dangling_doc_refs.py --ratchet` exit 0 before
  this edit. Measured this round (darwin/arm64, `tools/memslot.py --gb 8`;
  no docker/podman/colima/lima/qemu binary on PATH, no `~/.lima`):
  `test_formal_elf_runtime_run.py` `11/11` exit 0 (execution half SKIP);
  `test_formal_elf_runtime_bind.py` SKIP `0/0` exit 0;
  `test_formal_elf_needed_roundtrip.py` `142/142`;
  `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`;
  `test_formal_runtime_manifest_elf.py` 8/8;
  `test_formal_elf_dylink_command.py` `38/38`. Counts are identical to the
  prior entry; the only new facts are the HEAD/master hash above and this
  re-measurement at it. No compiled-path files touched, so no stdlib compile
  owed. The exact Linux steps and red-fix routing in the prior entry govern
  unchanged.
- 2026-12-14 (branch `work/a20n368-formal-elf-runtime-not-built-p`; round 5,
  doc stays open, nothing code-changed): sole remainder remains the Linux
  execution run only; a darwin SKIP is never claimed as the Done-when pass.
  HEAD `9dcfcc38a` equals `master` at check time (`git merge-base
  --is-ancestor` both ways, 0 commits either side). The Linux Stage-A
  `-Wl,-U` fix `aa4223885` (landed as `d62b10b67`) remains an ancestor of
  HEAD, as do all prerequisites cited above. All five suite registrations
  and every cascade doc from the prior entry are still present; no
  pre-deletion here; `tools/dangling_doc_refs.py --ratchet` exit 0 before
  this edit. Measured this round (darwin/arm64, `tools/memslot.py --gb 8`;
  no docker/podman/colima/lima/qemu binary on PATH, no `~/.lima`):
  `test_formal_elf_runtime_run.py` `11/11` exit 0 (execution half SKIP);
  `test_formal_elf_runtime_bind.py` SKIP `0/0` exit 0;
  `test_formal_elf_needed_roundtrip.py` `142/142`;
  `test_formal_elf_exit_status.py` `47/47`;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`;
  `test_formal_runtime_manifest_elf.py` 8/8;
  `test_formal_elf_dylink_command.py` `38/38`. Counts are identical to the
  prior entry; the only new facts are the HEAD/master hash above and this
  re-measurement at it. No compiled-path files touched, so no stdlib compile
  owed. The exact Linux steps and red-fix routing in the prior entry govern
  unchanged.
