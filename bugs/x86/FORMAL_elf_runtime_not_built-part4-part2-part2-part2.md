SPLIT: FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part1, FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part2, FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part3

# FORMAL ELF: a computed value returned through an ordinary formal function from a word-shaped helper exits with the interpreter's value (Linux runner)

Part 2 of the replan of bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2.md (see its SPLIT line).
Depends on FORMAL_elf_runtime_not_built-part4-part2-part2-part1 (the harness `test_formal_elf_runtime_run.py`
and its literal-return case, which must be landed first).

## Goal

The exit-value proof must hold for a value that is computed, not only a literal. Part1 proves
`def main(): return mojo_strlen("hello")`. This part adds a case in which the helper's result flows through
an ordinary (non-`mojo_*`) formal function and through arithmetic before reaching the return register, so a
defect in return-value handling or the runtime call ABI cannot hide behind a value that happens to be right.

## Acceptance

- `test_formal_elf_runtime_run.py` gains a second program in its table of cases, for example:

      def scale(s):
          return mojo_strlen(s) * 2 + 1

      def main():
          return scale("hello")

  (expected exit value 11, computed by the interpreter, not hardcoded).
- For that case the same checks as part1 hold: `DT_NEEDED` names the runtime library, the loader does not
  fail, and the image's exit code equals the `python3 fire.py run` exit code of the same source.
- The table-driven structure is kept: the case is one more entry, not a copied test body.
- Any defect the run exposes is fixed on the ELF path of `formal/build.py` or `formal/elf.py` in the same
  commit, with the case covering it. A defect too large for an easy part is filed under `bugs/` and this part
  is PARTIAL; the expected value is never changed to match a wrong image.

## Done when

The same test file, `test_formal_elf_runtime_run.py`, now runs two cases and exits 0 on a Linux host, with
its last line `2/2 checks passed` (or the N/N count for its full case set):

    python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py

On darwin the test prints SKIP and exits 0 with 0 checks. That does NOT count as the part being done. The
controller must route this part to a Linux runner.

## Status

- Planned 2026-12-11 by the replan of bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2.md. Nothing
  run on Linux yet; no code changed.

## PARKED 2026-12-13 — cold-resume state (respin worker `a20ao3-formal-elf-runtime-no`)

Claim: `a20ao3-formal-elf-runtime-no` (registered by parent via `tools/control.py`, 24h; do NOT
release/renew on resume without checking). Worktree:
`work/a20ao3-formal-elf-runtime-no`, branch
`work/a20ao3-formal-elf-runtime-no`. This doc was moved `bugs/mid/` -> `bugs/xhard/` as part of the
park (landing stack regenerates indexes; README/index/citations/gates/suite registry deliberately
untouched by the park commit).

What this respin did BEFORE parking (investigation only — NO code/test/doc fix work was landed;
the worktree was clean at park time, so there is no checkpoint commit):

- Read `CLAUDE.md`, this doc, the parent `bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2.md`,
  part1 (`bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2-part1.md`), the exit-status pin doc
  (since deleted with its fix, commit `549142359`), the build-and-bind doc and
  `test_formal_elf_runtime_bind.py`.
- Established the host is darwin/arm64 with NO Linux execution avenue: no docker/podman/colima/lima/
  qemu binaries, no `~/.lima`, no Docker container dir (rechecked). Per this doc's Done-when, a darwin
  SKIP does NOT count as done, so a full-fix verdict was never available on this host.
- Measured baseline on clean master (HEAD `b9bd9d3c7`): `python3 tools/memslot.py --gb 8 --label
  a20ao3-formal-elf-runtime-no -- python3 test_formal_elf_needed_roundtrip.py` -> `7/7 checks passed`.
  A follow-on baseline `test_formal_elf_runtime_bind.py` run was still queued in memslot (96/96 GB in
  use by other lanes, 15 ahead) when the server restarted and cancelled it: UNVERIFIED, re-run it on
  resume before trusting it as a baseline.
- Confirmed master (`b9bd9d3c7`) has NONE of the ELF-run work: no `test_formal_elf_runtime_run.py`,
  no `test_formal_elf_exit_status.py`, no `elf_interp_name`/`dt_runpath_names`/`PT_INTERP` in
  `formal/`, and the x86-64 startup stub still ends in `encode_ret()` (`formal/x86_64_codegen.py`
  ~line 1249).

Key discovery — two prior unmerged lanes already did this bug's work; do NOT reimplement from scratch.
Resume plan was (and still is) to consolidate lane B onto current master by cherry-pick, in order,
skipping its doc-only commits (see remaining items):

- Lane B `work/bug-formal-elf-runtime-not-built-part4-p-4` (tip `6cfad67da`; merge-base with master
  `7a7929475`; NO master commits since that base touched `formal/elf.py`, `formal/build.py`,
  `formal/x86_64_codegen.py` or `test_formal_elf_needed_roundtrip.py`, so cherry-picks should apply
  near-cleanly):
  1. `2229b73b5` x86-64 ELF startup stub exits via `exit(main's value)` (`_emit_call_exit`)
     instead of `ret` (ret pops argc as a return address on Linux), plus new
     `test_formal_elf_exit_status.py` (10/10 there), deletes the exit-status pin doc
     the then-root exit-status pin doc (its fix is `549142359` on current master), adds an
     arm64 entry-returns-to-kernel doc (arm64 half, separate open bug), deletes a LAND decision
     doc for this bug (since deleted), edits the parent
     part2 doc's dependency line, regenerates `bugs/OPEN_WORK.md` (expect conflict/staleness vs
     master — resolve by regenerating with `python3 tools/formal_doc_index.py --write` on the
     current tree, never by taking the lane's index wholesale).
  2. `adea014fe` PT_INTERP + DT_RUNPATH on dynamic ELF (`elf.elf_interp_name`,
     `elf.dt_runpath_names`, `build.py::_elf_runpath_dirs` threading through exec/dylib/namespace
     sites, `compute_got_addrs` sizing), needed-roundtrip pins, and harness v1
     `test_formal_elf_runtime_run.py`.
  3. `21237f2a2` congruent PT_LOADs with headers mapped (first PT_LOAD at file offset 0,
     `p_vaddr = base - text_file_offset`, page-aligned globals offset; pre-fix
     `test_formal_elf_needed_roundtrip.py` 30/49 -> 49/49 there). LOCUS if it regresses:
     `formal/elf.py::_layout`/`_assemble`.
  4. `78065ee86` THIS part: table-driven `CASES = [(name, program, oracle)]` with the literal case
     (PROGRAM imported from the bind test) and the computed `scale` case; expected value PRINTED by
     the Python twin (`len` for `mojo_strlen`, 5 and 11) because `python3 fire.py run` measurably
     cannot oracle it (rejects `mojo_strlen`, exit 1; discards `main()`'s return, exits 0) — that
     deviation from the literal Acceptance wording is documented in the harness docstring and must
     be carried into this doc's Status on resume. NOTE: this commit's doc hunks target the OLD root
     paths (this doc's old root path, which master has since moved under `bugs/hard/` and
     this park moved to `bugs/xhard/`); resolve doc hunks manually, do not let cherry-pick recreate
     the root path.
  5. `d3cbe53a0` `formal/elf.py` module-docstring update for the loadable layout (cosmetic, last).
  SKIP lane B doc-only commits `a10a339dc`, `f73e1a11d`, `9b47f6657` (status entries superseded by a
  fresh dated Status here) and `6cfad67da` (a DIFFERENT bug's doc:
  a doc for a different bug (the x86_64 half-by-value parameter) — not on master, out of scope).
- Lane A `work/a20-formal-elf-runtime-not-built-part4` tip `f81669566` is an independent, INFERIOR
  duplicate (PT_INTERP/DT_RUNPATH + literal-only harness on base `cf4aa5a36`; lacks the exit-stub fix
  and PT_LOAD congruence). Do not cherry-pick it if lane B lands; integrator should dedupe/ADAPT
  rather than merge both. Neither lane ever ran Linux either.

Remaining items, in order, on resume:

1. On a Linux runner (or any ELF host): run the Done-when command
   `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`
   after landing the cherry-picks above. It must exit 0 with its printed `N/N checks passed` (lane B
   harness prints `10/10` on darwin for the host-independent half; the Linux count adds execution
   checks per case). ONLY then: delete this doc in the same commit, run
   `python3 tools/dangling_doc_refs.py --ratchet` until clean, and
   `python3 tools/formal_doc_index.py --write` if this doc is in the formal index.
2. If the image is refused at exec on Linux: next suspect is the segment table (`readelf -l` on the
   produced image), not codegen; if it exits with a wrong value, fix `formal/build.py`/`formal/elf.py`
   (or the x86-64 stub in `formal/x86_64_codegen.py`) and NEVER change the oracle to match a wrong
   image. The arm64 exit-stub half is a separate filed doc on the lane-B branch (added by
   `2229b73b5`, not on master — see the Status below); a Linux arm64 host would hit it —
   target x86_64.
3. On darwin after cherry-picks, re-measure (expected from lane B's records, treat as claims to
   re-verify, not facts): `test_formal_elf_exit_status.py` 10/10,
   `test_formal_elf_needed_roundtrip.py` 49/49, `test_formal_elf_runtime_run.py` 10/10 with execution
   SKIP, `test_formal_elf_runtime_bind.py` SKIP 0/0, `test_formal_runtime_manifest_elf.py` 8/8,
   `test_formal_x86_64_call_tree.py` 14/14. Known pre-existing darwin noise (lane B `6cfad67da`):
   x86-64 runtime builds die on `__fp16` by-value params in `fire_runtime.h`/`fire_runtime.c` —
   affects `test_formal_runtime_link.py`/`test_formal_x86_64_dylib.py` on darwin only, not this bug.
4. Verdict available on resume: PARTIAL (structure + host-independent pins landed, Linux execution
   unrun) unless/until item 1 passes on Linux, in which case FULL: delete this doc in that commit.

Blockers/caveats: (a) no Linux host/container/emulator on the parked darwin worker — the sole hard
blocker for FULL; (b) lane A/lane B duplication needs integrator dedupe; (c) baseline
`test_formal_elf_runtime_bind.py` unverified (cancelled by server restart, see above); (d) commits on
this branch at park time: NONE beyond master `b9bd9d3c7` except the park commits themselves (doc move
+ this section) — no source/test changes were made or left uncommitted by this respin.

## Status (2026-12-13, xhard resume): lane-B consolidation landed; verdict PARTIAL (Linux execution unrun)

Branch `work/a20n71-formal-elf-runtime-not-built-p`. Unparked to `bugs/hard/` (`f27e9f7cd`, move only).

### Landed this round

- Lane-B cherry-picks onto current master, per the PARKED plan:
  `adea014fe` -> `6f3f0f0af` (PT_INTERP + DT_RUNPATH in `formal/elf.py`/`formal/build.py`, roundtrip
  pins, harness v1; applied cleanly, `build.py` auto-merged and reviewed);
  `21237f2a2` -> `612a70bd3` (congruent PT_LOADs); `78065ee86` -> `e78b63a2a` (THIS part: table-driven
  `CASES` with the computed `scale` case; its doc hunks resolved manually — the lane's root-path copy
  of this doc dropped, the part-1 doc's status hunk kept with the landing hash corrected);
  `d3cbe53a0` -> `cf71ff758` (elf.py module docstring).
- `2229b73b5` deliberately SKIPPED (superseded): master already carries the evolved form
  (`549142359`, stub exits via `exit_group` fed from the return register, pinned by the larger
  `test_formal_elf_exit_status.py`). Note the PARKED section's arm64 companion doc exists only on
  the lane-B branch, not on master; target x86_64 first, file the arm64 half separately if an
  arm64 Linux host is ever used.
- `182972f06`: the cherry-picked harness's stub-exit pin (an `exit` extern call below
  `func_offset`, lane-B era) read 8/10 on current master because the stub now leaves via the
  `exit_group` syscall. The pin now decodes the exit tail from the `compile_formal` result (ends
  in `syscall`, RAX loaded with 231, no `ret` in the tail) — same cases, same check count, aligned
  to the convention `test_formal_elf_exit_status.py` pins in full. The bare `_make_codegen` seam
  cannot be used for these programs (it refuses `mojo_strlen` without the linked library).
- Suite registration beside its ELF siblings: `formal-elf-runtime-run` (`tiny`, `check` bucket,
  measured row 0.1 GB) in `tools/suite.py`.

### Measured this round (darwin/arm64 host; no Linux avenue rechecked — no docker/podman/colima/
lima/qemu binaries, no `~/.lima`)

- `test_formal_elf_runtime_run.py` (the doc's named test): pre-alignment 8/10 under
  `tools/memslot.py --gb 8 --label formal-elf-run` (the superseded stub pin, both cases);
  post-alignment 10/10 direct (execution half SKIP, as designed) and PASS as the registered
  suite job `formal-elf-runtime-run` (peak 0.1 GB). A darwin pass is NOT the Done-when.
- Neighbours from PARKED item 3, all re-measured: `test_formal_elf_needed_roundtrip.py` 49/49;
  `test_formal_elf_exit_status.py` 47/47; `test_formal_elf_runtime_bind.py` SKIP 0/0 exit 0 (the
  park-time cancelled baseline is now verified); `test_formal_runtime_manifest_elf.py` 8/8;
  `test_formal_x86_64_call_tree.py` 14/14.
- Scope of the diff vs base: `formal/elf.py`, `formal/build.py`, the three ELF test files,
  `tools/suite.py`, docs — no compiled-path files, so no stdlib compile was owed/run.
  Registry honesty for the new registration is covered by the registered job's own PASS through
  the suite runner; the `suite-self-test` job itself is DISABLED by its bug doc's switch, and a
  direct `test_suite.py` run was stopped by hand after 15 minutes queued in memslot sweeps
  (55 GB admissions at ~105 GB system used) — no verdict either way, and none is claimed.

### Remaining (exact, integrator/Linux side)

1. On a Linux x86_64 host: `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3
   test_formal_elf_runtime_run.py` (or the registered `formal-elf-runtime-run` suite job). It
   must exit 0 with its printed `N/N checks passed` including the execution checks (both cases:
   loader does not fail, exit status equals the Python twin's printed value — 5 literal, 11
   computed). ONLY then: delete this doc in the same commit, fix citations, run
   `python3 tools/dangling_doc_refs.py --ratchet` until clean, and
   `python3 tools/formal_doc_index.py --write` if this doc is in the formal index.
2. If the image is refused at exec: suspect the segment table (`readelf -l` on the produced
   image) first, then `formal/elf.py::_layout`/`_assemble`; if it exits wrong, fix
   `formal/build.py`/`formal/elf.py` or the x86-64 stub in `formal/x86_64_codegen.py` — never
   change the oracle to match a wrong image.
3. Lane A remains an unmerged inferior duplicate; integrator dedupe only — do not merge both.

## Status (2026-12-14, a20n330 round 4): short refresh at 1facb64c3, Linux execution sole remainder (partial)

Branch `work/a20n330-formal-elf-runtime-not-built-p`; HEAD `1facb64c3a6475d23584e4929799fdbdcd25e32a`
equals master at measurement (merge-base the same). Ancestor check: both `-U` hashes `aa4223885`
and `d62b10b67` (the a20n263 land) are ancestors of HEAD/master, so the Linux Stage-A
`-Wl,-U` blocker named in earlier rounds is fixed on master; the dylink command pin below
exercises that path host-independently.

Measured fresh this round on darwin/arm64 under `tools/memslot.py --gb 8` (no
docker/podman/colima/lima/qemu found; execution avenue still absent):

- `test_formal_elf_runtime_run.py` (named test): `11/11 checks passed`, peak 0.2 GB,
  with the execution half printed `SKIP host container is 'macho', not ELF` — a darwin
  SKIP, explicitly not the Done-when; the 11 host-independent checks cover both `CASES`
  rows (literal and computed `scale`).
- `test_formal_elf_runtime_bind.py`: SKIP `0/0 checks passed`, exit 0.
- `test_formal_elf_needed_roundtrip.py`: `142/142 checks passed`.
- `test_formal_elf_exit_status.py`: `47/47 checks passed`.
- `test_formal_elf_dylink_command.py`: `38/38 checks passed`.
- `test_formal_runtime_manifest_elf.py`: `PASS=8 FAIL=0`.
- `python3 tools/dangling_doc_refs.py --ratchet`: exit 0 before and after this refresh.

No code changed this round. Sole remainder unchanged: on a Linux x86_64 host run the
Done-when memslot command above; it must exit 0 including the execution checks for both
cases (loader does not fail; exit status equals the Python twin, 5 literal and 11
computed). Only then delete this doc in the same commit and re-run the ratchet.
Darwin SKIP was not claimed as a pass for any execution half.

## Status (2026-12-14, a20n370 round 5): short refresh at 3f6fc91cf, Linux execution sole remainder (partial)

Branch `work/a20n370-formal-elf-runtime-not-built-p`; HEAD
`3f6fc91cf5f1bedc7be068e5dbc8eebaddfb79c7` equals master at measurement (merge-base
the same). Ancestor check: both `-U` hashes `aa4223885` and `d62b10b67` are ancestors
of HEAD and of master.

Measured fresh this round on darwin/arm64 under `tools/memslot.py --gb 8` (no
docker/podman/colima/lima/qemu found; execution avenue still absent):

- `test_formal_elf_runtime_run.py` (named test): `11/11 checks passed`, peak 0.1 GB,
  with the execution half printed `SKIP host container is 'macho', not ELF` — a darwin
  SKIP, explicitly not the Done-when; the 11 host-independent checks cover both `CASES`
  rows (literal and computed `scale`).
- `test_formal_elf_runtime_bind.py`: SKIP `0/0 checks passed`, exit 0.
- `test_formal_elf_needed_roundtrip.py`: `142/142 checks passed`.
- `test_formal_elf_exit_status.py`: `47/47 checks passed`.
- `test_formal_elf_dylink_command.py`: `38/38 checks passed`.
- `test_formal_runtime_manifest_elf.py`: `PASS=8 FAIL=0`.
- `python3 tools/dangling_doc_refs.py --ratchet`: exit 0 before this refresh.

No code changed this round. Sole remainder unchanged: on a Linux x86_64 host run the
Done-when memslot command above; it must exit 0 including the execution checks for both
cases (loader does not fail; exit status equals the Python twin, 5 literal and 11
computed). Only then delete this doc in the same commit and re-run the ratchet.
Darwin SKIP was not claimed as a pass for any execution half.
