SPLIT: FORMAL_elf_runtime_not_built-part1, FORMAL_elf_runtime_not_built-part4
# FORMAL: no ELF build of `runtime/`, so every `mojo_*` word-shaped call is unprovided on ELF

## Goal

`fmt="elf"` formal builds cannot link: `formal/build.py::runtime_library`
returns `None` for any `fmt != "macho"`, so no runtime object is ever produced
for ELF, and the bind audit refuses the image.

## Symptom (measured 2026-12-09, PEP 750 t-string work)

`fmt="elf"` builds of a program that calls any runtime helper refuse at the bind
audit with the runtime symbols dangling. The t-string constructors
`mojo_template_new` / `mojo_interpolation_new` are one instance; the printf
helpers are another. The refusal is the honest direction, but it means every ELF
build with a runtime call is unbuildable, not only t-strings.

## Expected

An ELF build of `runtime/` (the same `fire_runtime_*.c` sources the Mach-O path
compiles) producing objects for the ELF link line, so the bind audit can bind the
runtime symbols.

## Why this is hard-class

This is a container program, not a patch: a cross-compiling ELF toolchain for the
runtime, its own link line, and its own audit. It needs a decision on how the
ELF runtime is built (container image versus host cross toolchain) before the
work can be split into easy parts.

## Next step

Decide the toolchain (container image or host cross compiler for the runtime
sources), then split into parts that each add one runtime object to the ELF link
line, with a bind-audit test per part.

Named by: `bugs/focus/FORMAL_PEP750_tstring_proof_model.md` (round five, item 3).

## Status

- 2026-12-13 (branch `work/a20n195-formal-elf-runtime-not-built`; planning-grade
  reconciliation, doc stays open, nothing code-changed): the toolchain decision in
  "Next step" has been taken and most of the split has landed on master. What remains
  is exactly the Linux execution of two already-landed tests; no darwin run closes
  any of it.

### Landed on master (all verified ancestors of HEAD this round)

- Part 1 (`arches_of` reads ELF arch from `e_machine`): `c74d0e1ce`; its doc was
  deleted with the fix.
- Part 2 (runtime export manifest reads ELF exports): `704e9d578`; doc deleted
  with the fix.
- Part 3 (runtime offered on the ELF link line): `f240fbe91`; doc deleted with
  the fix. This is the decision the umbrella left open: the runtime is built by
  the host toolchain into the host container (`runtime_library`,
  `formal/build.py:22371`, gated on `fmt == default_format(arch)` at `:22410`;
  `_runtime_library_for`, `formal/build.py:22573`, same gate at `:22598`) — there
  is no container image and no cross compile, and the cross-host refusal is
  deliberate (a host-container unit must not go on the other container's link
  line; `_audit_link_line_containers`, `formal/build.py:1300`, refuses it by
  name). On a Linux host `default_format` is `elf`, so the runtime is offered.
- Build-and-bind test (`test_formal_elf_runtime_bind.py`): `37647af49`.
- `DT_NEEDED` writer fixes: `0407006ea` (round-trip; libc was listed twice),
  `e2263d592` (deps with no externs). Gnu-hash-only `.so` manifest read:
  `1eb6ebdf7`. Exit-status convention (stub leaves via `exit_group` fed from the
  return register): `549142359`.
- Lane-B consolidation (loader-visible image + execution harness, cherry-picked
  onto master): `6f3f0f0af` (PT_INTERP + DT_RUNPATH, harness v1), `612a70bd3`
  (congruent PT_LOADs with headers mapped), `e78b63a2a` (table-driven harness
  with the computed-value case), `cf71ff758` (elf.py docstring), `182972f06`
  (harness stub-exit pin aligned to the `exit_group` tail).

### Still open: the part4 descendant chain (8 docs survive, all Linux-only leaves)

`bugs/hard/FORMAL_elf_runtime_not_built-part4.md` and its descendants listed in
`bugs/OPEN_WORK.md` are still present; their host-independent halves (in-tree
tests `test_formal_elf_runtime_bind_wiring.py`, `test_formal_elf_dylink_command.py`,
`test_formal_runtime_elf_select_1.py`/`_2.py`/`_3.py`, the roundtrip, exit-status
and manifest pins, and the `test_formal_elf_runtime_run.py` harness) have landed.
The three leaf remainders, each its own doc with its own Done-when:

1. `bugs/x86/FORMAL_elf_runtime_not_built-part4-part1-part3-part3.md` — the bind
   test run on Linux (expects `5/5`).
2. `bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2-part1.md` — the literal
   case of the run harness executed on Linux.
3. `bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md` — the
   computed case (`scale`, expected 11) of the same harness executed on Linux.
   Its oracle is the Python twin printing its value, not `fire.py run` (measured
   reason recorded in the harness and that doc).

This umbrella doc therefore cannot be deleted yet: it is deleted in the same
commit that deletes the last surviving descendant, not before.

### Measured this round (darwin/arm64; execution halves SKIP, never counted as pass)

Host rechecked: `Darwin arm64`, no docker/podman/colima/lima/qemu binary on
PATH, no `~/.lima` — no Linux avenue on this worker. Under
`tools/memslot.py --gb 8`: `test_formal_elf_runtime_bind.py` SKIP `0/0` exit 0;
`test_formal_elf_runtime_run.py` `10/10` (execution half SKIP) exit 0;
`test_formal_elf_needed_roundtrip.py` `49/49`;
`test_formal_elf_exit_status.py` `47/47`;
`test_formal_elf_runtime_bind_wiring.py` `9/9`;
`test_formal_runtime_manifest_elf.py` 8/8. All five ELF suite registrations in
`tools/suite.py` (`formal-elf-runtime-bind-wiring`, `formal-elf-exit-status`,
`formal-elf-needed-roundtrip`, `formal-elf-runtime-bind`,
`formal-elf-runtime-run`) are present on master. No compiled-path files were
touched, so no stdlib compile was owed.

### Exact remaining steps (Linux runner, in order)

1. On any Linux host with a working `gcc`/`g++` (`runtime_dylib` probes via
   `toolchain_for`, `build_stdlib_dylib.py:269`; prefer x86_64 — see the arm64
   caveat below):
   `python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py`
   must exit 0 printing `5/5 checks passed`. Then delete leaf 1 above (and its
   parent part4-part1-part3 doc if its other children are already gone — they
   are: the dylink-command and selection-pin docs no longer exist) in that
   commit, with `python3 tools/dangling_doc_refs.py --ratchet` clean.
2. Same host:
   `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`
   must exit 0 with its printed `N/N checks passed` including the execution
   checks (literal case exits 5, computed case exits 11, loader does not fail,
   `DT_NEEDED`/`DT_RUNPATH`/`PT_INTERP` read back from the file). Then delete
   leaves 2 and 3 above, and each intermediate parent doc as it empties
   (part2-part2, part2, part1, part4), same commit, ratchet clean,
   `python3 tools/formal_doc_index.py --write` if any deleted doc is indexed.
3. Only when no descendant survives: delete this umbrella doc in that commit
   and re-run the ratchet to zero new citations. Do not regen
   `bugs/OPEN_WORK.md` by hand; the landing index regenerates it.
4. If a run fails, fix the stage it names, never the audit or the oracle:
   A — runtime build: `runtime_library` (`formal/build.py:22371`) ->
   `runtime_dylib` (`build_stdlib_dylib.py:2685`), `_dylink` (`:2619`).
   B — manifest: `runtime_manifest` (`formal/build.py:22322`) ->
   `elf_dylib_exports` (`formal/elf.py:849`).
   C — selection/audit: `_runtime_library_for` (`formal/build.py:22573`) fed by
   `_runtime_word_calls` (`:22419`); `_audit_link_line_containers` (`:1300`)
   refuses a wrong-container library — fix the stage that handed it over.
   D — `DT_NEEDED` in the file: `build_elf` (`formal/elf.py:622`),
   `elf_needed` (`:1087`), read back by `dt_needed_names` (`:1133`); if the
   loader refuses the image, `readelf -l` on the produced file first
   (segment table / `formal/elf.py` layout), then the x86-64 stub in
   `formal/x86_64_codegen.py`.
5. Arm64 caveat: the arm64 entry-returns-to-kernel half is not on master (it
   exists only on the unmerged lane branch at commit `2229b73b5`, with a second
   competing draft at `2c4363577` — dedupe, do not merge both). Target x86_64
   for step 2; adapt one of those drafts as its own doc only if an arm64 Linux
   host is ever used. The bind test in step 1 asks for the host's normalized
   arch and builds no runnable stub, so it is arch-agnostic.

