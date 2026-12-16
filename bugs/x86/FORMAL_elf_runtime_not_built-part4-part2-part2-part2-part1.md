# FORMAL ELF: the computed-value case runs on Linux and exits with the oracle's value (Linux x86_64 runner)

Part 1 of the replan of bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md (see its SPLIT line).
Prerequisite already on master: the table-driven harness `test_formal_elf_runtime_run.py` with both cases
(`literal`, and `computed` = `scale("hello")` where `scale(s) = mojo_strlen(s) * 2 + 1`), built by the
2026-12-13 consolidation recorded in the original doc's Status. Measured on darwin/arm64 2026-12-13:
10/10 host-independent checks pass and the execution half prints SKIP — that is NOT this part being done.

## Goal

Get a Linux x86_64 execution verdict for the computed case only: the image built from
`def scale(s): return mojo_strlen(s) * 2 + 1` / `def main(): return scale("hello")` actually runs under
the loader and exits with the value its Python twin prints (11), so a defect in argument passing,
return-value handling or the runtime call ABI cannot hide behind the literal case.

## Acceptance

- On a Linux x86_64 host, run the Done-when command below. The execution half must not print SKIP, and
  every `computed:` check must pass: the image builds, `DT_NEEDED` names the runtime library,
  `DT_RUNPATH` holds each non-libc `DT_NEEDED` file, stderr carries no shared-library load error, the
  exit status is not the loader's 127, and the exit status equals the Python twin's printed value.
- The expected value is the twin's printed output read by the test (`len(s) * 2 + 1` for `"hello"`),
  never a hardcoded 11 asserted in code and never `python3 fire.py run` (measured in the harness
  docstring: it rejects `mojo_strlen` and never carries `main`'s return in its exit code). Do not
  change the oracle to match a wrong image.
- Record in this doc's Status, in the landing commit: host (`uname -srm`), the exact command, and the
  full output tail including the final `N/N checks passed` line. A bare "passed on Linux" is not evidence.
- If any `computed:` check fails, this part is NOT done: record the failure evidence verbatim in Status
  (exit status, stderr, and `readelf -l` output on the produced image if exec is refused), commit that
  evidence, and leave the fix to part2 (exec refusal) or part3 (wrong exit value) of this replan.
- Closure, same commit as the green Linux run (per CLAUDE.md `## Bug docs`): `git rm` the original hard
  doc `bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md` and this part's doc, delete any
  still-open sibling contingency part of this replan that the green run made void, run
  `python3 tools/dangling_doc_refs.py --ratchet` until clean (rewrite citations to name the bug/fix, do
  not re-add the deleted path), and `python3 tools/formal_doc_index.py --write` if the original doc is
  in the formal index.

## Done when

`test_formal_elf_runtime_run.py` exits 0 on a Linux x86_64 host, its last line is `N/N checks passed`
(the landed harness counts per-check, not the original doc's stale `2/2`), the output contains no
execution-half SKIP line, and the `computed:` checks are among those counted:

    python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py

On darwin the execution half prints SKIP and adds no checks (measured 10/10, 2026-12-13). That does NOT
count as the part being done. The controller must route this part to a Linux x86_64 runner; do not target
an arm64 Linux host (the arm64 exit-stub half is a separate open problem, per the original doc's Status).

## Status

- Planned 2026-12-13 by the replan of the original doc. No code changed by this replan. Darwin baseline
  (this host, replan round): the Done-when command prints `SKIP ... run it on a Linux runner` then
  `10/10 checks passed`, exit 0 — host-independent half only.
- Next step: run the Done-when command on Linux x86_64 and record the verdict as above.
- 2026-12-13 (branch `work/a20n206-formal-elf-runtime-not-built-p`; planning-grade
  reconciliation, doc stays open, nothing code-changed — sole remainder is Linux
  execution, consistent with the umbrella `bugs/x86/FORMAL_elf_runtime_not_built.md`
  step 2 wording added the same day): HEAD is `8d5e43b18`, identical to `master`
  (`HEAD ancestor of master YES`, `master ancestor of HEAD YES`). Every landed part
  the umbrella names is an ancestor of HEAD this round: `c74d0e1ce`, `704e9d578`,
  `f240fbe91`, `37647af49`, `0407006ea`, `e2263d592`, `1eb6ebdf7`, `549142359`,
  `6f3f0f0af`, `612a70bd3`, `e78b63a2a` (table-driven harness with the computed
  `scale` case), `cf71ff758`, `182972f06` — all `ancestor YES`. The prerequisite
  harness `test_formal_elf_runtime_run.py` is therefore already on master with both
  `CASES` rows (`literal`, `computed`); nothing in this part remains to build.
- Measured this round on `Darwin 27.2.0 arm64` (no `docker`/`podman`/`colima`/`lima`/
  `qemu-x86_64` on PATH, no `~/.lima` — no Linux avenue on this host), under
  `tools/memslot.py --gb 8`: Done-when command prints
  `SKIP  host container is 'macho', not ELF: ... run it on a Linux runner` then
  `10/10 checks passed`, exit 0, peak 0.1 GB — host-independent half only (5 checks
  per case x 2 cases: image builds with a linked fake library, `DT_NEEDED`,
  `DT_RUNPATH`, `PT_INTERP`, stub `exit_group` tail). Companion measurement
  `test_formal_elf_runtime_bind.py` under the same wrapper: SKIP, `0/0 checks passed`,
  exit 0. Neither SKIP is this part being done; the execution half added no checks.
- Exact remaining step (Linux x86_64 runner only; do not target arm64 Linux — the
  arm64 exit-stub half is a separate open problem): on a host with working
  `gcc`/`g++`, run
  `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`.
  Done iff exit 0, no execution-half SKIP line, final line is the printed
  `N/N checks passed` with the `computed:` execution checks counted (image builds,
  `DT_NEEDED` names the runtime library, every non-libc `DT_NEEDED` file sits in a
  `DT_RUNPATH` dir, no loader load-error on stderr, exit status is not 127 and equals
  the Python twin's printed value `len("hello") * 2 + 1` = 11 — read by the test from
  the twin, never hardcoded, never `fire.py run`). Record in this doc's Status in the
  landing commit: `uname -srm`, the exact command, and the full output tail. If any
  `computed:` check fails, this part is NOT done: record exit status, stderr and
  `readelf -l` on the produced image verbatim and leave the fix to part2 (exec
  refusal) or part3 (wrong exit value) of this replan; never edit the oracle.
- Deletion-cascade position (only in the green-Linux-run commit, never on a darwin
  SKIP): delete this doc together with the original hard doc
  `bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md`, voiding the
  contingency siblings `...-part2-part2-part2-part2.md` (exec refusal) and
  `...-part2-part2-part2-part3.md` (wrong exit value) of this replan if the green run
  made them void; the same single harness run also executes the literal row, so per
  umbrella step 2 the literal leaf `bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2-part1.md`
  (a sibling lane's doc, not edited here) is deleted in that same landing, each
  intermediate parent (`...-part2-part2`, `...-part2`, `...-part4`) deleted as it
  empties, and the umbrella `bugs/x86/FORMAL_elf_runtime_not_built.md` deleted last,
  only when no descendant survives. That commit also runs
  `python3 tools/dangling_doc_refs.py --ratchet` clean (rewrite citations to name the
  bug/fix, do not re-add deleted paths) and
  `python3 tools/formal_doc_index.py --write` if any deleted doc is in the formal
  index. Do not regen `bugs/OPEN_WORK.md` by hand; the landing index regenerates it.
- 2026-12-13 (branch `work/a20n233-formal-elf-runtime-not-built-p`; planning-grade
  reconciliation, doc stays open, nothing code-changed — sole remainder is Linux
  execution): HEAD is `9fbce9ba7`, identical to `master` (`HEAD ancestor of master
  YES`, `master ancestor of HEAD YES`). Every landed part named above is an
  ancestor of both HEAD and `master` this round: `c74d0e1ce`, `704e9d578`,
  `f240fbe91`, `37647af49`, `0407006ea`, `e2263d592`, `1eb6ebdf7`, `549142359`,
  `6f3f0f0af`, `612a70bd3`, `e78b63a2a` (table-driven harness with the computed
  `scale` case), `cf71ff758`, `182972f06` — all `ancestor YES`. The prerequisite
  harness `test_formal_elf_runtime_run.py` is therefore already on master with
  both `CASES` rows (`literal`, `computed`); nothing in this part remains to build.
- Measured this round on `Darwin 27.2.0 arm64` (no `docker`/`podman`/`colima`/
  `lima`/`qemu-x86_64` on PATH, no `~/.lima` — no Linux avenue on this host),
  under `tools/memslot.py --gb 8`: Done-when command prints
  `SKIP  host container is 'macho', not ELF: ... run it on a Linux runner` then
  `10/10 checks passed`, exit 0, peak 0.1 GB — host-independent half only (5
  checks per case x 2 cases). Companion `test_formal_elf_runtime_bind.py` under
  the same wrapper: SKIP, `0/0 checks passed`, exit 0. Neither SKIP is this part
  being done; the execution half added no checks and was never claimed as a pass.
- Exact remaining step (Linux x86_64 runner only; do not target arm64 Linux —
  the arm64 exit-stub half is a separate open problem): on a host with working
  `gcc`/`g++`, run
  `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`.
  Done iff exit 0, no execution-half SKIP line, final line is the printed
  `N/N checks passed` with the `computed:` execution checks counted (image
  builds, `DT_NEEDED` names the runtime library, every non-libc `DT_NEEDED`
  file sits in a `DT_RUNPATH` dir, no loader load-error on stderr, exit status
  is not 127 and equals the Python twin's printed value `len("hello") * 2 + 1`
  = 11 — read by the test from the twin, never hardcoded, never `fire.py run`).
  Record in this doc's Status in the landing commit: `uname -srm`, the exact
  command, and the full output tail. If any `computed:` check fails, this part
  is NOT done: record exit status, stderr and `readelf -l` on the produced
  image verbatim and leave the fix to part2 (exec refusal) or part3 (wrong
  exit value) of this replan; never edit the oracle.
- Deletion-cascade position (only in the green-Linux-run commit, never on a
  darwin SKIP): delete this doc together with the original hard doc
  `bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md`, voiding
  the contingency siblings `...-part2-part2-part2-part2.md` (exec refusal) and
  `...-part2-part2-part2-part3.md` (wrong exit value) if the green run made
  them void; the literal leaf
  `bugs/x86/FORMAL_elf_runtime_not_built-part4-part2-part2-part1.md` is deleted in
  that same landing (the single harness run also executes the literal row),
  each intermediate parent (`...-part2-part2`, `...-part2`, `...-part4`)
  deleted as it empties, and the umbrella
  `bugs/x86/FORMAL_elf_runtime_not_built.md` deleted last, only when no
  descendant survives. That commit also runs
  `python3 tools/dangling_doc_refs.py --ratchet` clean (rewrite citations to
  name the bug/fix, do not re-add deleted paths) and
  `python3 tools/formal_doc_index.py --write` if any deleted doc is in the
  formal index. Do not regen `bugs/OPEN_WORK.md` by hand; the landing index
  regenerates it.
- 2026-12-14 (branch `work/a20n268-formal-elf-runtime-not-built-p`; short
  Status refresh recording the `-U` unblock, doc stays open — sole remainder
  is still Linux execution): HEAD is `d62b10b67`, identical to `master`;
  `aa4223885` (GNU `--undefined` off Darwin, ld64 `-U` Darwin-only) and its
  land `d62b10b67` are ancestors of both, as are all parts named above.
  The Linux Stage-A `-Wl,-U,malloc` blocker recorded previously is therefore
  fixed on master in principle; it was not and cannot be exercised on this
  darwin host.
- Measured this round on `Darwin 27.2.0 arm64` (no `docker`/`podman`/
  `colima`/`lima`/`qemu-x86_64` on PATH, no `~/.lima`) under
  `tools/memslot.py --gb 8`: `test_formal_elf_runtime_run.py` prints the
  execution-half SKIP then `11/11 checks passed`, exit 0, peak 0.1 GB (the
  11th check over the a20n233 round is the CPU-bounded-run pin);
  `test_formal_elf_runtime_bind.py`: SKIP, `0/0 checks passed`, exit 0;
  `test_formal_elf_needed_roundtrip.py`: `142/142 checks passed`, exit 0,
  including the exec-refusal pins (`874d781f0`);
  `test_formal_elf_dylink_command.py`: `38/38 checks passed`, exit 0.
  The darwin SKIPs add no execution checks and are not claimed as a pass.
  Exact remaining step and the deletion-cascade position are unchanged from
  the 2026-12-13 entry above: run the Done-when command on a Linux x86_64
  host and record `uname -srm`, the exact command and the full output tail.
- 2026-12-14 (branch `work/a20n297-formal-elf-runtime-not-built-p`; round-4
  short refresh, doc stays open — sole remainder is still Linux execution):
  HEAD started this round at `828400795`, identical to `master`; `master`
  then advanced to `ca8f5f81c` (2 commits, GPU-only diff, no ELF harness
  files), so HEAD is an ancestor of `master` and `master` is 2 ahead. The
  `-U` fix `aa4223885` and its land `d62b10b67` (a20n263), `874d781f0`, and
  every part named in the entries above are ancestors of both HEAD and
  `master` — re-checked this round, all YES. Re-measured on
  `Darwin 27.2.0 arm64` under `tools/memslot.py --gb 8` (no
  `docker`/`podman`/`colima`/`lima`/`qemu-x86_64` on PATH, no `~/.lima`):
  `test_formal_elf_runtime_run.py` SKIP then `11/11 checks passed`, exit 0;
  `test_formal_elf_runtime_bind.py` SKIP, `0/0 checks passed`, exit 0;
  `test_formal_elf_needed_roundtrip.py` `142/142`, exit 0;
  `test_formal_elf_dylink_command.py` `38/38`, exit 0;
  `test_formal_elf_exit_status.py` `47/47`, exit 0;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`, exit 0. The darwin SKIPs
  add no execution checks and are not claimed as a pass. Exact remaining
  step and the deletion-cascade position are unchanged from the
  2026-12-13 / a20n268 entries above.
- 2026-12-14 (branch `work/a20n319-formal-elf-runtime-not-built-p`; round-6
  short refresh, doc stays open — sole remainder is still Linux execution):
  HEAD is `991f634a8`, identical to `master` at round start (both ancestor
  checks YES). The `-U` fix `aa4223885` and its land `d62b10b67`, plus
  `874d781f0` and every part named in the entries above, re-checked this
  round as ancestors of both HEAD and `master` — all YES.
- Measured this round on `Darwin 27.2.0 arm64` under `tools/memslot.py
  --gb 8` (no `docker`/`podman`/`colima`/`lima`/`qemu-x86_64` on PATH, no
  `~/.lima`): `test_formal_elf_runtime_run.py` SKIP then `11/11 checks
  passed`, exit 0; `test_formal_elf_runtime_bind.py` SKIP, `0/0 checks
  passed`, exit 0; `test_formal_elf_needed_roundtrip.py` `142/142`, exit 0;
  `test_formal_elf_dylink_command.py` `38/38`, exit 0;
  `test_formal_elf_exit_status.py` `47/47`, exit 0;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`, exit 0. The darwin SKIPs
  add no execution checks and are not claimed as a pass. Exact remaining
  step and the deletion-cascade position are unchanged from the entries
  above.
- 2026-12-14 (branch `work/a20n332-formal-elf-runtime-not-built-p`; round-7
  short refresh, doc stays open — sole remainder is still Linux execution):
  HEAD is `ef1f9cbce`, identical to `master` at round start (both ancestor
  checks YES). The `-U` fix `aa4223885` and its land `d62b10b67`, plus
  `874d781f0` and every part named in the entries above, re-checked this
  round as ancestors of both HEAD and `master` — all YES.
- Measured this round on `Darwin 27.2.0 arm64` under `tools/memslot.py
  --gb 8` (no `docker`/`podman`/`colima`/`lima`/`qemu-x86_64` on PATH, no
  `~/.lima`): `test_formal_elf_runtime_run.py` SKIP then `11/11 checks
  passed`, exit 0; `test_formal_elf_runtime_bind.py` SKIP, `0/0 checks
  passed`, exit 0; `test_formal_elf_needed_roundtrip.py` `142/142`, exit 0;
  `test_formal_elf_dylink_command.py` `38/38`, exit 0;
  `test_formal_elf_exit_status.py` `47/47`, exit 0;
  `test_formal_elf_runtime_bind_wiring.py` `9/9`, exit 0. The darwin SKIPs
  add no execution checks and are not claimed as a pass. Exact remaining
  step and the deletion-cascade position are unchanged from the entries
  above.
- 2026-12-14 (branch `work/a20n332-formal-elf-runtime-not-built-p`; wrap-up):
  owner reorg `1863d6031` moves this doc family to the x86 lanes at parent
  landing. No new probes this wrap-up; the in-flight round-7 slice is
  `d9c37a448` with its green tests recorded above. Sole remainder is still
  Linux execution.
