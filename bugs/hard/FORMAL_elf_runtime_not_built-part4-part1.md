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
- 2026-12-13 (branch `work/a20n208-formal-elf-runtime-not-built-p`, at master base
  `1d9182cb0`; planning-grade reconciliation, doc stays open, nothing code-changed):
  the sole remainder of this part is the Linux execution of the already-landed
  Done-when test, exactly as the umbrella's 2026-12-13 reconciliation in
  `bugs/hard/FORMAL_elf_runtime_not_built.md` records for the whole family.
  - Ancestor-checked against master this round: prerequisite part2 `704e9d578`
    and part3 `f240fbe91` (named in this doc's header), and `37647af49`, which
    added `test_formal_elf_runtime_bind.py`. All are ancestors of master. The
    test file on master is the current one (it asks for the host's normalized
    arch via `target_arch.normalize_arch`, never a hardcoded arch).
  - Measured on this darwin/arm64 worker under
    `python3 tools/memslot.py --gb 8`: `test_formal_elf_runtime_bind.py` prints
    `SKIP host container is 'macho', not ELF`, `0/0 checks passed`, exit 0 --
    by this doc's Done-when that skip does NOT count as done, and it is not
    claimed as a pass here. Host-independent neighbours measured the same way:
    `test_formal_elf_runtime_run.py` `10/10` (execution half SKIP),
    `test_formal_elf_needed_roundtrip.py` `49/49`,
    `test_formal_elf_exit_status.py` `47/47`,
    `test_formal_elf_runtime_bind_wiring.py` `9/9`,
    `test_formal_runtime_manifest_elf.py` 8/8. No Linux avenue exists on this
    worker: Darwin arm64, and no docker/podman/colima/lima/qemu binary on
    PATH and no `~/.lima`. No compiled-path files were touched by this round,
    so no stdlib compile was owed.
  - Exact remaining step, on any Linux host with a working `gcc`/`g++`
    (arm64 or x86_64 -- the bind test asks for the host's normalized arch and
    builds no runnable stub, so it is arch-agnostic for this part):

        python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py

    Pass is exit 0 printing `5/5 checks passed`: the image returns without
    `FormalBuildError`, `mojo_strlen` is in `runtime_calls` (bound, not
    dangling), the runtime library is on the link line, `DT_NEEDED` read back
    from the file names it, and every linked library is a `DT_NEEDED`. If it
    fails, fix the stage the failure names, never the audit or the test
    (line numbers verified at the branch base above; the fuller Stage A-D
    guide is in the parent part3 doc while it survives):
    A -- runtime build: `runtime_library` (`formal/build.py:22433`, gated on
    `fmt == default_format(arch)`) -> `runtime_dylib`
    (`build_stdlib_dylib.py:2710`), `_dylink` (`:2644`).
    B -- manifest: `runtime_manifest` (`formal/build.py:22384`) ->
    `elf_dylib_exports` (`formal/elf.py:849`).
    C -- selection/audit: `_runtime_library_for` (`formal/build.py:22635`,
    same `fmt` gate) fed by `_runtime_word_calls` (`:22481`);
    `_audit_link_line_containers` (`:1300`) refuses a wrong-container
    library -- fix the stage that handed it over.
    D -- `DT_NEEDED` in the file: `build_elf` (`formal/elf.py:622`),
    `elf_needed` (`:1087`), read back by `dt_needed_names` (`:1133`).
  - Deletion-cascade position: this doc is `part4-part1`. Its `part1-part1`
    and `part1-part2` children are already gone (the selection pins landed
    and their docs were deleted, per the SPLIT line); the surviving
    descendant chain is `part4-part1-part3` -> its leaf
    `part4-part1-part3-part3` (in `bugs/mid/`), whose `part1`/`part2`
    children are likewise already gone. When the Linux command above passes,
    delete that leaf and the part3 parent in that commit, then delete this
    doc in the same commit as it empties, with
    `python3 tools/dangling_doc_refs.py --ratchet` clean (zero new
    citations). The `part4` doc and the umbrella survive until the sibling
    `part4-part2` chain is also Linux-passed and deleted; do not delete them
    here, and do not hand-edit `bugs/OPEN_WORK.md` (the landing index
    regenerates it).
- 2026-12-13 (branch `work/a20n240-formal-elf-runtime-not-built-p`, HEAD =
  master `cb29f79e2`, 0 ahead / 0 behind; round-2 refresh, doc stays open,
  no code changed): sole remainder unchanged -- Linux execution of
  `test_formal_elf_runtime_bind.py`.
  - Ancestors re-verified vs master: `704e9d578`, `f240fbe91`, `37647af49`
    (and prior base `1d9182cb0`) are all ancestors of HEAD/master.
  - Re-measured at HEAD under `python3 tools/memslot.py --gb 8` on this
    darwin/arm64 worker (no docker/podman/colima/lima/qemu on PATH, no
    `~/.lima`): bind prints `SKIP host container is 'macho', not ELF`,
    `0/0 checks passed`, exit 0 -- not done and not claimed as a pass.
    Neighbours at identical counts to the entry above, all exit 0:
    `test_formal_elf_runtime_run.py` 10/10 (execution half SKIP),
    `test_formal_elf_needed_roundtrip.py` 49/49,
    `test_formal_elf_exit_status.py` 47/47,
    `test_formal_elf_runtime_bind_wiring.py` 9/9,
    `test_formal_runtime_manifest_elf.py` 8/8.
  - Registrations and stage lines re-grepped at HEAD (new check):
    `tools/suite.py:4555` registers `formal-elf-runtime-bind` (mem `tiny`,
    desc notes the darwin 0/0 SKIP), with wiring/exit-status/needed/run at
    `:4541`/`:4546`/`:4550`/`:4560` and all five appended to the `check`
    bucket at `:6483-6487`. The Stage A-D lines in the entry above are
    unchanged at HEAD: `formal/build.py:1300,22384,22433,22481,22635`;
    `formal/elf.py:622,849,1087,1133`; `build_stdlib_dylib.py:2644,2710`.
    The only diffs to `formal/build.py`/`build_stdlib_dylib.py` since
    `1d9182cb0` are docstring count bumps, with no line drift.
  - Linux step unchanged, exact command:
    `python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py`
    must exit 0 printing `5/5 checks passed` on a Linux host with a working
    `gcc`/`g++` (host-normalized arch). Cascade unchanged from the entry
    above: on that pass, delete leaf `part4-part1-part3-part3`, its
    `part4-part1-part3` parent, and this doc in the same commit with
    `python3 tools/dangling_doc_refs.py --ratchet` zero-new; the `part4`
    doc and umbrella wait for the sibling `part4-part2` chain.
- 2026-12-14 (branch `work/a20n262-formal-elf-runtime-not-built-p`, HEAD =
  master `48e0f4552`, 0 ahead / 0 behind; round-3 refresh, doc stays open,
  no code changed): sole remainder unchanged -- Linux execution of
  `test_formal_elf_runtime_bind.py`.
  - Ancestors re-verified vs master: `704e9d578`, `f240fbe91`, `37647af49`
    and round-2 master `cb29f79e2` are all ancestors of HEAD/master.
  - Re-measured at HEAD under `python3 tools/memslot.py --gb 8` on this
    darwin/arm64 worker (no docker/podman/colima/lima/qemu on PATH, no
    `~/.lima`): bind prints `SKIP host container is 'macho', not ELF`,
    `0/0 checks passed`, exit 0 -- not done and not claimed as a pass.
    Neighbours, all exit 0: `test_formal_elf_needed_roundtrip.py` 49/49,
    `test_formal_elf_exit_status.py` 47/47,
    `test_formal_elf_runtime_bind_wiring.py` 9/9,
    `test_formal_runtime_manifest_elf.py` 8/8. One count moved:
    `test_formal_elf_runtime_run.py` is now 11/11 (was 10/10) -- its
    execution half still SKIPs on darwin -- because `bba5582b5` routed
    both of its runs through the CPU-bounded budget and added the
    every-run-is-CPU-bounded check.
  - New drift since round 2: `e4fa19845` shortened the
    `formal-x86-cost-baseline` comment in `tools/suite.py`, shifting the
    ELF registrations up two lines -- wiring `:4539`, exit-status `:4544`,
    needed-roundtrip `:4548`, bind `:4553`, run `:4558`, and the `check`
    bucket appends at `:6481-6485` (bind still `tiny`, darwin 0/0 SKIP
    noted). The Stage A-D lines above are unchanged at HEAD
    (`formal/build.py:1300,22384,22433,22481,22635`;
    `formal/elf.py:622,849,1087,1133`; `build_stdlib_dylib.py:2644,2710`):
    the only diffs to `formal/build.py`/`build_stdlib_dylib.py` since
    `cb29f79e2` are docstring count bumps (1222->1223 and 1102->1103
    entry points), with no line drift. No compiled-path files were
    touched by this round, so no stdlib compile was owed.
  - Linux step and deletion cascade unchanged from the entries above.
- 2026-12-14 (branch `work/a20n310-formal-elf-runtime-not-built-p`, HEAD =
  master `a5d20eb1b`, 0 ahead / 0 behind; round-4 refresh, doc stays open,
  no code changed): the Linux Stage-A `-Wl,-U` blocker is fixed on master,
  so Linux execution of `test_formal_elf_runtime_bind.py` is the sole
  remainder.
  - Ancestors re-verified vs master: `704e9d578`, `f240fbe91`, `37647af49`,
    `cb29f79e2`, `48e0f4552`, and the a20n263 fix `aa4223885` (landed by
    `d62b10b67`) are all ancestors of HEAD/master. `_dylink` now feeds GNU
    ld `-Wl,--undefined=<sym>` off Darwin and keeps ld64 `-Wl,-U,<sym>`
    Darwin-only; that pin passes host-independently (below).
  - Re-measured at HEAD under `python3 tools/memslot.py --gb 8` on this
    darwin/arm64 worker (no docker/podman/colima/lima/qemu on PATH, no
    `~/.lima`): bind prints `SKIP host container is 'macho', not ELF`,
    `0/0 checks passed`, exit 0 -- not done and not claimed as a pass.
    Neighbours, all exit 0: `test_formal_elf_runtime_run.py` 11/11
    (execution half SKIP), `test_formal_elf_needed_roundtrip.py` 142/142
    (was 49/49 in round 3), `test_formal_elf_exit_status.py` 47/47,
    `test_formal_elf_runtime_bind_wiring.py` 9/9,
    `test_formal_runtime_manifest_elf.py` 8/8, and the a20n263 pin
    `test_formal_elf_dylink_command.py` 38/38.
  - Line drift at HEAD: Stage lines in `formal/build.py`
    (`:1300,22384,22433,22481,22635`) and `formal/elf.py`
    (`:622,849,1087,1133`) are unchanged; in `build_stdlib_dylib.py`
    `_dylink` is now `:2656` (was `:2644`) and `runtime_dylib` `:2732`
    (was `:2710`). Suite registrations moved to wiring `:4591`,
    exit-status `:4596`, needed-roundtrip `:4600`, bind `:4605`, run
    `:4610`, with the `check` bucket appends at `:6533-6537` (bind still
    `tiny`, darwin 0/0 SKIP noted). No compiled-path files were touched
    by this round, so no stdlib compile was owed.
  - Linux step and deletion cascade unchanged from the entries above:
    on a Linux host the bind command must exit 0 printing
    `5/5 checks passed`; the darwin SKIP here does not count as done.
- 2026-12-14 (branch `work/a20n333-formal-elf-runtime-not-built-p`, HEAD
  `7d382b79d`, master `d957543ac`, 0 ahead / 7 behind; round-5 refresh, doc
  stays open, no code changed): Linux execution is still the sole remainder.
  - Ancestors re-verified vs master and HEAD: `704e9d578`, `f240fbe91`,
    `37647af49`, `cb29f79e2`, `48e0f4552`, `a5d20eb1b`, and the `-U` fix
    `aa4223885` landed by `d62b10b67` are all ancestors. The 7 commits
    HEAD..master touch none of this doc, `formal/build.py`,
    `formal/elf.py`, `build_stdlib_dylib.py`, `tools/suite.py`, or the
    named ELF tests (diff empty for those paths).
  - Re-measured at HEAD under `python3 tools/memslot.py --gb 8` on this
    darwin/arm64 worker (no docker/podman/colima/lima/qemu on PATH, no
    `~/.lima`): bind prints `SKIP host container is 'macho', not ELF`,
    `0/0 checks passed`, exit 0 -- not done and not claimed as a pass.
    Neighbours identical to round 4, all exit 0:
    `test_formal_elf_runtime_run.py` 11/11 (execution half SKIP),
    `test_formal_elf_needed_roundtrip.py` 142/142,
    `test_formal_elf_exit_status.py` 47/47,
    `test_formal_elf_runtime_bind_wiring.py` 9/9,
    `test_formal_runtime_manifest_elf.py` 8/8,
    `test_formal_elf_dylink_command.py` 38/38. No stage or suite line
    drift since round 4; `python3 tools/dangling_doc_refs.py --ratchet`
    exits 0. No compiled-path files were touched, so no stdlib compile
    was owed.
  - Linux step and deletion cascade unchanged from the entries above:
    on a Linux host the bind command must exit 0 printing
    `5/5 checks passed`; the darwin SKIP here does not count as done.
- 2026-12-14 (branch `work/a20n368-formal-elf-runtime-not-built-p`, HEAD =
  master `7f6d66b5f`, 0 ahead / 0 behind; round-6 refresh, doc stays open,
  no code changed): Linux execution is still the sole remainder.
  - Ancestors re-verified vs master: `704e9d578`, `f240fbe91`, `37647af49`,
    `cb29f79e2`, `48e0f4552`, `a5d20eb1b`, `7d382b79d`, `d957543ac`, and the
    `-U` fix `aa4223885` landed by `d62b10b67` are all ancestors of HEAD.
  - Re-measured at HEAD under `python3 tools/memslot.py --gb 8` on this
    darwin/arm64 worker (no docker/podman/colima/lima/qemu on PATH, no
    `~/.lima`): bind prints `SKIP host container is 'macho', not ELF`,
    `0/0 checks passed`, exit 0 -- not done and not claimed as a pass.
    Neighbours identical to round 5, all exit 0:
    `test_formal_elf_runtime_run.py` 11/11 (execution half SKIP),
    `test_formal_elf_needed_roundtrip.py` 142/142,
    `test_formal_elf_exit_status.py` 47/47,
    `test_formal_elf_runtime_bind_wiring.py` 9/9,
    `test_formal_runtime_manifest_elf.py` 8/8,
    `test_formal_elf_dylink_command.py` 38/38.
  - Only drift since round 5 (`d957543ac`): docstring count bumps in
    `formal/build.py` (1223/599 -> 1229/604, at `_runtime_library_for`) and
    `build_stdlib_dylib.py` (1103 -> 1109, at `runtime_export_entries`);
    `tools/suite.py` dropped the `runtimediff` `disabled=` marker, shifting
    the ELF registrations up one line -- wiring `:4590`, exit-status `:4595`,
    needed-roundtrip `:4599`, bind `:4604`, run `:4609`, `check` appends
    `:6532-6536` (bind still `tiny`, darwin 0/0 SKIP noted). Stage A-D lines
    unchanged (`formal/build.py:1300,22384,22433,22481,22635`;
    `formal/elf.py:622,849,1087,1133`; `build_stdlib_dylib.py:2656,2732`).
    `python3 tools/dangling_doc_refs.py --ratchet` exits 0. No
    compiled-path files were touched, so no stdlib compile was owed.
  - Linux step and deletion cascade unchanged: on a Linux host the bind
    command must exit 0 printing `5/5 checks passed`.
