SPLIT: FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part3-part1, FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part3-part2, FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part3-part3

# FORMAL ELF: fix a wrong exit value from the computed-case image in return handling (Linux x86_64 runner)

Part 3 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md (see its SPLIT line).
Contingency part: it activates only on part1's recorded evidence (`...-part2-part2-part2-part1.md`) that
the Linux run executes the computed-case image but it exits with the wrong value (exit status differs
from the Python twin's printed 11), not on an exec/loader refusal before `main` (that is part2).

## Goal

If the computed-case image runs on Linux x86_64 but exits with a value other than its Python twin's
printed output, trace the value through the ordinary-function call (`scale`), the `* 2 + 1` arithmetic
and the startup stub's exit tail, and fix the defect so the image exits with the oracle's value (11) —
a defect in return-value handling or the runtime call ABI must not hide behind the literal case.

## Acceptance

- Start only from part1's recorded failure evidence in its Status (command, host, exit status, stderr).
  Re-run the Done-when command on Linux x86_64 and reproduce the wrong exit before changing code;
  record in this doc's Status: actual exit status vs the twin's printed value, and which `computed:`
  check failed.
- Localize in this order, by evidence not by guess: (1) startup-stub exit tail — decode it against the
  convention `test_formal_elf_exit_status.py` pins (return register parked across the flush, status
  register, `exit_group` syscall 231, no `ret`); (2) the `mojo_strlen` call ABI / GOT binding in
  `formal/build.py` and `formal/elf.py`; (3) `scale`'s argument/return handling and arithmetic in the
  x86_64 codegen path (`formal/x86_64_codegen.py`). Fix only at the locus the evidence implicates.
- Fix in the same commit, with a regression pin next to the existing tests for that locus
  (`test_formal_elf_runtime_run.py` for the linked-image tail, `test_formal_elf_exit_status.py` for the
  stub chain, `test_formal_elf_needed_roundtrip.py` for file properties) — host-independent where the
  defect is decodable from the produced code/file, so it is caught on darwin too.
- The expected value stays the Python twin's printed output (`len(s) * 2 + 1` for `"hello"`, computed by
  running the twin, never hardcoded). Never change the oracle, the `CASES` table shape, or an expected
  value to match a wrong image; never special-case the input string.
- If part1's (or part2's) Linux run passes clean, this part is void: do not invent a fix. The worker
  landing that green verdict deletes this doc in the same commit (with the ratchet below) instead of
  working it.
- Closure, same commit as the green Linux run (per CLAUDE.md `## Bug docs`): `git rm` the original hard
  doc `bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md`, this part's doc, and any
  still-open sibling contingency part of this replan that the green run made void; run
  `python3 tools/dangling_doc_refs.py --ratchet` until clean (rewrite citations to name the bug/fix, do
  not re-add deleted paths); `python3 tools/formal_doc_index.py --write` if the original doc is indexed.

## Done when

`test_formal_elf_runtime_run.py` exits 0 on a Linux x86_64 host, its last line is `N/N checks passed`,
the output contains no execution-half SKIP line, and the previously failing `computed:` exit-value
check passes against the twin's printed value:

    python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py

On darwin the execution half prints SKIP (measured 10/10 host-independent checks, 2026-12-13). That does
NOT count as the part being done, even with a new host-independent pin green. The controller must route
this part to a Linux x86_64 runner; do not target an arm64 Linux host (the arm64 exit-stub half is a
separate open problem).

## Status

- Planned 2026-12-13 by the replan of the original doc. No code changed by this replan; no wrong exit
  has been observed yet — part1's verdict decides whether this part activates or is deleted as void.
- Next step: take part1's recorded evidence; if it shows a wrong exit value, reproduce and fix as above.
- 2026-12-13 (branch `work/a20n210-formal-elf-runtime-not-built-p`; planning-grade
  reconciliation, doc stays open, nothing code-changed — sole remainder is Linux
  execution, consistent with the umbrella `bugs/hard/FORMAL_elf_runtime_not_built.md`
  steps 2/5 wording added the same day): HEAD is `7493f6fcd`, identical to `master`
  (`HEAD ancestor of master YES`, `master ancestor of HEAD YES`). Every landed part
  the umbrella names is an ancestor of HEAD and of `master` this round: `c74d0e1ce`,
  `704e9d578`, `f240fbe91`, `37647af49`, `0407006ea`, `e2263d592`, `1eb6ebdf7`,
  `549142359`, `6f3f0f0af`, `612a70bd3`, `e78b63a2a` (table-driven harness with the
  computed `scale` case), `cf71ff758`, `182972f06` — all `ancestor YES`. The
  prerequisite harness `test_formal_elf_runtime_run.py` is therefore already on
  master with both `CASES` rows (`literal`, `computed`); nothing remains to build
  for this contingency part, and no code was changed by this round.
- Measured this round on `Darwin 27.2.0 arm64` (`uname -srm`; no
  `docker`/`podman`/`colima`/`lima`/`qemu-x86_64` on PATH, no `~/.lima` — no Linux
  avenue and no Linux x86_64 runner on this host), under
  `tools/memslot.py --gb 8`: `test_formal_elf_runtime_run.py` prints
  `SKIP host container is 'macho', not ELF: ... run it on a Linux runner` then
  `10/10 checks passed`, exit 0, peak 0.2 GB (host-independent half only);
  `test_formal_elf_exit_status.py` 47/47 exit 0; `test_formal_elf_needed_roundtrip.py`
  49/49 exit 0; companion `test_formal_elf_runtime_bind.py` SKIP `0/0 checks passed`
  exit 0. The execution-half SKIP is NOT this part being done and NOT evidence for
  or against a wrong exit value: no Linux run has happened yet, so this contingency
  part is neither activated (no wrong-exit evidence from part1) nor void (no green
  Linux run to void it) — do not invent a fix on a darwin SKIP.
- Exact remaining step (Linux x86_64 runner only; do not target arm64 Linux — the
  arm64 exit-stub half is a separate open problem): run
  `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`.
  Done iff exit 0, no execution-half SKIP line, final line is the printed
  `N/N checks passed` with the `computed:` execution checks counted and passing
  against the Python twin's printed value (`len("hello") * 2 + 1` = 11, read by the
  test from the twin, never hardcoded, never `python3 fire.py run`). If the run
  passes clean, this part is void (below). If it reaches `main` but exits wrong,
  record in this Status: actual exit status vs the twin's printed value and which
  `computed:` check failed, then localize by evidence in this order — (1) startup-stub
  exit tail against the convention `test_formal_elf_exit_status.py` pins (return
  register parked across the flush, status register, `exit_group` syscall 231, no
  `ret`); (2) the `mojo_strlen` call ABI / GOT binding in `formal/build.py` and
  `formal/elf.py`; (3) `scale`'s argument/return handling and `* 2 + 1` arithmetic
  in `formal/x86_64_codegen.py` — and fix only at the locus the evidence implicates,
  with a host-independent regression pin next to the existing tests for that locus
  (`test_formal_elf_runtime_run.py` for the linked-image tail,
  `test_formal_elf_exit_status.py` for the stub chain,
  `test_formal_elf_needed_roundtrip.py` for file properties). Never change the
  oracle, the `CASES` shape, or an expected value to match a wrong image. An
  exec/loader refusal before `main` is part2's evidence, not this part's.
- Deletion-cascade position (only in the green-Linux-run commit, never on a darwin
  SKIP): if the Linux run passes clean this doc is void and is deleted in that same
  commit (by the worker landing part1's green verdict, or by this part's fix landing)
  together with the original hard doc
  `bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md`, the sibling
  contingency `...-part2-part2-part2-part2.md` (exec refusal) if the green run made
  it void, and part1 itself; per umbrella step 2 the same single harness run also
  executes the literal row, so the literal leaf
  `bugs/FORMAL_elf_runtime_not_built-part4-part2-part2-part1.md` (a sibling lane's
  doc, not edited here) goes in that same landing, each intermediate parent
  (`...-part2-part2`, `...-part2`, `...-part1`, `...-part4`) deleted as it empties,
  and the umbrella `bugs/hard/FORMAL_elf_runtime_not_built.md` deleted last, only
  when no descendant survives. That commit also runs
  `python3 tools/dangling_doc_refs.py --ratchet` clean (rewrite citations to name
  the bug/fix, do not re-add deleted paths) and
  `python3 tools/formal_doc_index.py --write` if any deleted doc is in the formal
  index. Do not regen `bugs/OPEN_WORK.md` by hand; the landing index regenerates it.
  No compiled-path files were touched this round, so no stdlib compile was owed.
- 2026-12-13 (branch `work/a20n242-formal-elf-runtime-not-built-p`; round-2
  refresh, doc stays open, nothing code-changed — sole remainder is still
  Linux execution): HEAD is `1f6d68255`, identical to `master` (`HEAD
  ancestor of master YES`, `master ancestor of HEAD YES`); the landed parts
  named above (`c74d0e1ce` … `182972f06`, plus `16d440fa5`) are all ancestors
  of HEAD/master this round. Part1's Linux verdict still does not exist on
  master: its doc's last touch is `2d541bef3` (the a20n233 darwin-SKIP
  refresh) and the doc is still present, so this contingency is neither
  activated (no wrong-exit evidence) nor void (no green Linux run) — do not
  invent a fix on a darwin SKIP. Since `7493f6fcd` (the a20n210 round above),
  `test_formal_elf_runtime_run.py`, `test_formal_elf_exit_status.py`,
  `test_formal_elf_needed_roundtrip.py`, `formal/elf.py` and
  `formal/x86_64_codegen.py` are unchanged; the only change to
  `formal/build.py` is a docstring count (`1221` → `1222` entry points, in
  `a1a86efc2`), which touches no exit tail, GOT binding or codegen.
- Measured this round on `Darwin 27.2.0 arm64` (no `docker`/`podman`/
  `colima`/`lima`/`qemu-x86_64` on PATH, no `~/.lima` — no Linux avenue on
  this host), under `tools/memslot.py --gb 8`:
  `test_formal_elf_runtime_run.py` prints the macho SKIP then
  `10/10 checks passed`, exit 0, peak 0.1 GB (host-independent half only);
  `test_formal_elf_exit_status.py` 47/47 exit 0;
  `test_formal_elf_needed_roundtrip.py` 49/49 exit 0; companion
  `test_formal_elf_runtime_bind.py` SKIP `0/0 checks passed` exit 0. The
  execution-half SKIP is NOT this part being done and NOT evidence for or
  against a wrong exit value. Exact remaining step unchanged from the
  a20n210 entry above: the Linux x86_64 Done-when run in its Status, then
  localize/fix only on wrong-exit evidence, or delete this doc as void only
  in a green-Linux-run commit (deletion cascade unchanged). No
  compiled-path files were touched this round, so no stdlib compile was owed.
- 2026-12-14 (branch `work/a20n279-formal-elf-runtime-not-built-p`; round-3
  refresh, doc stays open, nothing code-changed — sole remainder is still
  Linux execution, now unblocked in principle): HEAD is `09d28ecaa`,
  identical to `master` (ancestor both ways). The Linux Stage-A `-Wl,-U`
  blocker is fixed on master: `aa4223885` (the `_dylink` undefined-flag
  fix, GNU `--undefined` off Darwin) landed via `d62b10b67`, both ancestors
  of HEAD/master — so building the ELF runtime on Linux is no longer
  refused at Stage-A; that unblock is not this part's green run, and no
  wrong-exit evidence has appeared on master since, so this contingency
  remains neither activated (no wrong exit observed) nor void (no green
  Linux run). Since `1f6d68255` (the a20n242 round above),
  `formal/elf.py`, `formal/x86_64_codegen.py` and
  `test_formal_elf_exit_status.py` are unchanged; `formal/build.py` is a
  docstring count only (`1222` → `1223`); `test_formal_elf_runtime_run.py`
  gained the CPU-bounded-runs pin (`bba5582b5`) and
  `test_formal_elf_needed_roundtrip.py` gained host-independent
  exec-refusal pins (`874d781f0`) — no exit-tail, GOT-binding or codegen
  change is implicated by either.
- Measured this round on `Darwin 27.2.0 arm64` (no `docker`/`podman`/
  `colima`/`lima`/`qemu-x86_64` on PATH, no `~/.lima` — no Linux avenue on
  this host), under `tools/memslot.py --gb 8`:
  `test_formal_elf_runtime_run.py` prints the macho SKIP then
  `11/11 checks passed`, exit 0, peak 0.2 GB (host-independent half only);
  `test_formal_elf_exit_status.py` 47/47 exit 0;
  `test_formal_elf_needed_roundtrip.py` 142/142 exit 0;
  `test_formal_elf_dylink_command.py` 38/38 exit 0 (the `-U` fix's own
  host-independent pin); companion `test_formal_elf_runtime_bind.py`
  SKIP `0/0 checks passed` exit 0. The execution-half SKIP is NOT done
  and NOT evidence for or against a wrong exit. Exact remaining step
  unchanged from the a20n210 entry above: the Linux x86_64 Done-when run,
  then localize/fix only on wrong-exit evidence, or delete this doc as
  void only in a green-Linux-run commit (deletion cascade unchanged).
  No compiled-path files were touched this round, so no stdlib compile
  was owed.
- 2026-12-14 (branch `work/a20n313-formal-elf-runtime-not-built-p`; round-5
  refresh, doc stays open, nothing code-changed — sole remainder is still
  Linux execution): HEAD is `fd2aa7d34`, identical to `master` (ancestor
  both ways); `aa4223885` and `d62b10b67` are ancestors of both. Since
  `09d28ecaa` (the round-3 entry above), the five named elf tests and
  `formal/elf.py`, `formal/x86_64_codegen.py`, `formal/build.py` are
  unchanged (empty diff for those paths). Part1's doc is still present
  (last touch `8abaf896f`, its round-4 refresh) with no Linux verdict, so
  this contingency is still neither activated nor void. Measured this
  round on `Darwin 27.2.0 arm64` (no `docker`/`podman`/`colima`/`lima`/
  `qemu-x86_64` on PATH, no `~/.lima`), under `tools/memslot.py --gb 8`:
  `test_formal_elf_runtime_run.py` SKIP then `11/11 checks passed` exit 0
  peak 0.1 GB; `test_formal_elf_exit_status.py` 47/47;
  `test_formal_elf_needed_roundtrip.py` 142/142;
  `test_formal_elf_dylink_command.py` 38/38;
  `test_formal_elf_runtime_bind.py` SKIP `0/0`. The execution-half SKIP
  is NOT done and NOT evidence for or against a wrong exit. Exact
  remaining step and deletion cascade unchanged from the entries above:
  the Linux x86_64 Done-when run, then localize/fix only on wrong-exit
  evidence, or delete as void only in a green-Linux-run commit. No
  compiled-path files were touched, so no stdlib compile was owed.
- 2026-12-14 (branch `work/a20n325-formal-elf-runtime-not-built-p`; round-6
  refresh, doc stays open, nothing code-changed — sole remainder is still
  Linux execution): HEAD is `7c2189b3a`, identical to `master` (ancestor
  both ways); `aa4223885` and `d62b10b67` are ancestors of both. Since
  `fd2aa7d34` (the round-5 entry above), the five named elf tests and
  `formal/elf.py`, `formal/x86_64_codegen.py`, `formal/build.py` are
  unchanged (empty diff for those paths). Part1's doc is still present
  (last touch `1a9581519`, its round-6 refresh) with no Linux verdict, so
  this contingency is still neither activated nor void. Measured this
  round on `Darwin 27.2.0 arm64` (no `docker`/`podman`/`colima`/`lima`/
  `qemu-x86_64` on PATH, no `~/.lima`), under `tools/memslot.py --gb 8`:
  `test_formal_elf_runtime_run.py` SKIP then `11/11 checks passed` exit 0
  peak 0.2 GB; `test_formal_elf_exit_status.py` 47/47;
  `test_formal_elf_needed_roundtrip.py` 142/142;
  `test_formal_elf_dylink_command.py` 38/38;
  `test_formal_elf_runtime_bind.py` SKIP `0/0`. The execution-half SKIP
  is NOT done and NOT evidence for or against a wrong exit. Exact
  remaining step and deletion cascade unchanged from the entries above:
  the Linux x86_64 Done-when run, then localize/fix only on wrong-exit
  evidence, or delete as void only in a green-Linux-run commit. No
  compiled-path files were touched, so no stdlib compile was owed.
- 2026-12-14 (branch `work/a20n364-formal-elf-runtime-not-built-p`; round-7
  refresh, doc stays open, nothing code-changed — sole remainder is still
  Linux execution): HEAD is `1e8e74105`, identical to `master` (ancestor
  both ways); `aa4223885` and `d62b10b67` are ancestors of both. Since
  `7c2189b3a` (the round-6 entry above), the five named elf tests,
  `formal/elf.py` and `formal/x86_64_codegen.py` are unchanged;
  `formal/build.py` is a docstring count only (`1223` → `1225` entry
  points, `38acff983`). Part1's doc is still present (last touch
  `d9c37a448`, its round-7 refresh) with no Linux verdict, so this
  contingency is still neither activated nor void. Measured this round
  on `Darwin 27.2.0 arm64` (no `docker`/`podman`/`colima`/`lima`/
  `qemu-x86_64` on PATH, no `~/.lima`), under `tools/memslot.py --gb 8`:
  `test_formal_elf_runtime_run.py` SKIP then `11/11 checks passed` exit 0
  peak 0.1 GB; `test_formal_elf_exit_status.py` 47/47;
  `test_formal_elf_needed_roundtrip.py` 142/142;
  `test_formal_elf_dylink_command.py` 38/38;
  `test_formal_elf_runtime_bind.py` SKIP `0/0`. The execution-half SKIP
  is NOT done and NOT evidence for or against a wrong exit. Exact
  remaining step and deletion cascade unchanged from the entries above:
  the Linux x86_64 Done-when run, then localize/fix only on wrong-exit
  evidence, or delete as void only in a green-Linux-run commit. No
  compiled-path files were touched, so no stdlib compile was owed.
- 2026-12-14 (branch `work/a20n388-formal-elf-runtime-not-built-p`; round-8
  refresh, doc stays open, nothing code-changed — sole remainder is still
  Linux execution): HEAD is `770a36dbc`, identical to `master` (ancestor
  both ways); every hash named in the entries above (`c74d0e1ce` …
  `182972f06`, `16d440fa5`, `aa4223885`, `d62b10b67`, `38acff983`) is an
  ancestor of both this round. Since `1e8e74105` (the round-7 entry above),
  the five named elf tests and `formal/elf.py` are unchanged;
  `formal/build.py` (docstring count `1225` → `1230`, plus tuple-key
  evidence in `fe99880fa`) and `formal/x86_64_codegen.py` (element-wise
  tuple-key dict compare, `fe99880fa`) changed, with no exit-tail,
  GOT-binding or `scale` return/arithmetic change in the diff. Part1's
  doc is still present (last touch `d9c37a448`, its round-7 refresh)
  with no Linux verdict, so this contingency is still neither activated
  nor void. Measured this round on `Darwin 27.2.0 arm64` (no
  `docker`/`podman`/`colima`/`lima`/`qemu-x86_64`/`qemu-system-x86_64`/
  `x86_64-linux-gnu-gcc`/`x86_64-linux-gnu-ld`/`ld.lld` on PATH, no
  `~/.lima`, no `~/.colima` — no Linux avenue on this host), under
  `tools/memslot.py --gb 8`: `test_formal_elf_runtime_run.py` SKIP then
  `11/11 checks passed` exit 0 peak 0.1 GB;
  `test_formal_elf_exit_status.py` 47/47;
  `test_formal_elf_needed_roundtrip.py` 142/142;
  `test_formal_elf_dylink_command.py` 38/38;
  `test_formal_elf_runtime_bind.py` SKIP `0/0`. The execution-half SKIP
  is NOT done and NOT evidence for or against a wrong exit. Exact
  remaining step and deletion cascade unchanged from the entries above:
  the Linux x86_64 Done-when run, then localize/fix only on wrong-exit
  evidence, or delete as void only in a green-Linux-run commit. No
  compiled-path files were touched, so no stdlib compile was owed.
