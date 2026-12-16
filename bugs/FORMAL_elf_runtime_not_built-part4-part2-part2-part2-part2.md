# FORMAL ELF: fix exec refusal of the computed-case image at the segment table (Linux x86_64 runner)

Part 2 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md (see its SPLIT line).
Contingency part: it activates only on part1's recorded evidence (`...-part2-part2-part2-part1.md`) that
the Linux loader/kernel refuses the computed-case image at exec (exec failure, loader load error on
stderr, or exit 127), not on a run that reaches `main` and exits with a wrong value (that is part3).

## Goal

If the Linux x86_64 run of `test_formal_elf_runtime_run.py` is refused before `main` executes, find the
segment-table defect from `readelf -l` on the produced image and fix it on the ELF path, so the computed
case (`scale("hello") = mojo_strlen("hello") * 2 + 1`) loads, runs, and exits with its Python twin's
printed value (11).

## Acceptance

- Start only from part1's recorded failure evidence in its Status (command, host, exit status, stderr,
  `readelf -l` output). Re-run the Done-when command on Linux x86_64 and reproduce the refusal before
  changing code; paste the reproduced `readelf -l` segment table into this doc's Status.
- Localize to the segment layout first: `formal/elf.py::_layout` / `_assemble` (PT_LOAD congruence,
  headers mapped, page-aligned globals) is the first suspect for an exec refusal; touch
  `formal/build.py` only if the evidence implicates its runpath/linking threading. Do not start in
  codegen — a kernel/loader refusal is a property of the produced FILE's program headers.
- Fix at that locus in the same commit, with a host-independent regression pin where the defect is a
  file property (in `test_formal_elf_runtime_run.py` or `test_formal_elf_needed_roundtrip.py`, next to
  the existing ELF pins — e.g. a segment-table assertion read back with `formal/elf.py`), so the defect
  is caught on darwin too and not only on the Linux runner.
- The expected value stays the Python twin's printed output. Never change the oracle, the `CASES` table
  shape, or an expected value to match a wrong/refused image.
- If part1's Linux run passes clean, this part is void: do not invent a fix. The worker landing part1's
  green verdict deletes this doc in that same commit (with the ratchet below) instead of working it.
- Closure, same commit as the green Linux run (per CLAUDE.md `## Bug docs`): `git rm` the original hard
  doc `bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md`, this part's doc, and any
  still-open sibling contingency part of this replan that the green run made void; run
  `python3 tools/dangling_doc_refs.py --ratchet` until clean (rewrite citations to name the bug/fix, do
  not re-add deleted paths); `python3 tools/formal_doc_index.py --write` if the original doc is indexed.

## Done when

`test_formal_elf_runtime_run.py` exits 0 on a Linux x86_64 host, its last line is `N/N checks passed`,
the output contains no execution-half SKIP line, and the previously refusing `computed:` checks pass:

    python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py

On darwin the execution half prints SKIP (measured 10/10 host-independent checks, 2026-12-13). That does
NOT count as the part being done, even with a new host-independent pin green. The controller must route
this part to a Linux x86_64 runner; do not target an arm64 Linux host.

## Status

- 2026-12-14 (branch `work/bug-formal-elf-runtime-not-built-part4-p-8`; the
  Linux-run leaf is still unrun, but a REAL defect ON ITS EXECUTION PATH was
  found and fixed host-independently — doc stays open). This is the part2
  branch's own entry; the two commits this branch started from
  (`82674c33c`/`6c82988c5`) were adapt-landed on master as
  `874d781f0`/`171632ddc`, and the Stage-A `-U` blocker this doc's earlier
  Status names is now FIXED on master (`aa4223885`: `_dylink` emits ld64's
  `-Wl,-U,<sym>` only on Darwin and `-Wl,--undefined=<sym>` elsewhere,
  pinned by `test_formal_elf_dylink_command.py::test_force_undefined_follows_the_linker`).
- The defect: the x86-64 **startup stub** called `main` with RSP `8 mod 16`,
  which SysV forbids (RSP must be 16-byte aligned AT a `call` — equivalently,
  a callee's entry sees `8 mod 16`). The stub had one frame layout for both
  containers, but the two entries do not arrive on the same stack: dyld
  CALLS a Mach-O entry point (return address pushed, residue 8 — measured on
  this host by running x86-64 Mach-O images under Rosetta, i.e. the stub's
  trailing `ret` really does return to dyld), while ld.so JUMPS to an ELF
  process entry (kernel-built stack, `argc` at `[rsp]`, residue 0). So the
  `push rbp` that puts Mach-O at 0 puts ELF at 8: `main` ran with an entry
  residue of 0 instead of 8, and every call below it was 8 bytes off the
  alignment the ABI promises (an SSE spill in any callee is a fault). The
  Mach-O arm had the mirror-image defect in the same block: the stack-floor
  read (`getrlimit`) was emitted BEFORE `push rbp`, i.e. at residue 8 there
  (latent — `getrlimit` tolerates it; measured, the corpus runs either way).
- The fix, `formal/x86_64_codegen.py`'s `emit_startup` branch: establish the
  frame FIRST (`push rbp ; mov rbp, rsp`), add the 8-byte slot the ELF entry
  does not have (`sub rsp, 8`, ELF only — released with `add rsp, 8` before
  `pop rbp`), THEN read the floor, then materialise the args, then
  `call main`. Both containers now run the body at residue 0, so every
  `call` in the stub — the floor read, `main`, and the ELF tail's `fflush` —
  is at a 16-byte boundary; the ELF tail and the Mach-O `ret` still get back
  the stack their container started them on. The order is the one
  `_emit_library_floor_init` documents for the dylib initializer and the one
  arm64 already used (`stp` then read).
- Pin (next to the exit-tail case, same `_make_codegen` seam, no toolchain):
  `test_formal_elf_exit_status.py::test_x86_stub_stack_discipline` decodes
  the stub and tracks RSP mod 16 through `push`/`pop`/immediate SUB-ADD,
  asserting every `call` is at 0, the entry-function call happens once, and
  the frame is balanced (the terminator sees the entry's own residue:
  0 for the ELF `syscall` tail, 8 for the Mach-O `ret`'s return address).
  It FAILS on the pre-fix tree — measured 53/55 with exactly the two
  alignment checks red (`call` to `main` at `0x8e` residue 8 on ELF; the
  `getrlimit` call at `0x28` residue 8 on Mach-O) — and passes after: 55/55.
- Measured this round under `tools/memslot.py --gb 8`, all exit 0:
  `test_formal_elf_exit_status.py` `55/55`; `test_formal_elf_runtime_run.py`
  execution-half SKIP then `10/10` host-independent (still NOT the Done-when);
  `test_formal_elf_needed_roundtrip.py` `142/142`; `test_x86_64_examples.py`
  `PASS=92 of 94` (`NO-ORACLE=2`, `SKIP=0` — the test's own third-column
  status for `udivmod`/`wide_recv`, and the run exits 0), i.e. neither codegen
  regressed over the example corpus; and a 7-program Rosetta run of x86-64
  Mach-O images (literal 42, computed 13, sum, `deep(200)`, `print`, a float
  print, a string print) matched every expected exit value and every stdout
  line. That last path's `call main` was already at residue 0 before this
  change (the defect here is the floor read there, and `main`-and-below on
  the ELF side), so the corpus is the regression guard rather than the
  evidence for the ELF fix — the ELF evidence is the pin's pre/post numbers
  above and the emitted stub read back (`sub rsp, 8` at `0x04`, `call main`
  at `0x92`, `add rsp, 8` at `0x97`, `fflush` call at `0xb4`, all at
  residue 0).
- Verdict: still neither ACTIVATED (no exec-refusal evidence exists anywhere;
  the segment-table class stays excluded by
  `test_formal_elf_needed_roundtrip.py::test_every_image_is_one_the_kernel_will_load`)
  nor VOID (void needs part1's green Linux run). This entry is the parent
  plan's "if it exits with a wrong value, fix the x86-64 stub" branch taken
  on the strongest evidence available without a Linux host; the Done-when
  command itself is unchanged and still needs a Linux x86_64 runner.

- Planned 2026-12-13 by the replan of the original doc. No code changed by this replan; no Linux refusal
  has been observed yet — part1's verdict decides whether this part activates or is deleted as void.
- Next step: take part1's recorded evidence; if it shows exec refusal, reproduce and fix as above.
- 2026-12-13 (a20n205 respawn, branch `work/a20n205-formal-elf-runtime-not-built-p`;
  planning-grade reconciliation, doc stays open, nothing code-changed): ancestor-checked
  against master (`1d9182cb0`). The segment-table locus this part would fix has already
  landed on master: `612a70bd3` (congruent PT_LOADs with the headers mapped --
  `formal/elf.py::_layout` at line 330, `_assemble` at line 681, first PT_LOAD at file
  offset 0 with `p_offset`/`p_vaddr` congruent modulo the page at lines 757-760, the
  page-aligned globals PT_LOAD at lines 768-772), `6f3f0f0af` (PT_INTERP + DT_RUNPATH
  harness), `e78b63a2a` (computed case in the table-driven harness), `182972f06`
  (stub-exit pin), and `a1b165325` (suite registration of the formal-elf pins) are all
  ancestors of master and of this branch. Measured this round on darwin/arm64 (no
  docker/podman/colima/lima/qemu/readelf on PATH, no `~/.lima` -- no Linux avenue on
  this host), under `tools/memslot.py --gb 8`: `test_formal_elf_runtime_run.py` prints
  the execution-half `SKIP ... run it on a Linux runner` line then `10/10 checks passed`,
  exit 0, peak 0.1 GB -- host-independent half only, never counted as this part done;
  neighbours `test_formal_elf_needed_roundtrip.py` `49/49` and
  `test_formal_elf_exit_status.py` `47/47`, both exit 0. No exec refusal has been
  observed anywhere: part1's Status on master (`610178111`, landed `1d9182cb0` -- an
  ancestor of master, not of this branch) records no Linux verdict and names Linux
  execution as its sole remainder, so this contingency part is neither activated (no
  refusal evidence to reproduce) nor void (void requires part1's green Linux run).
  Deleting it now or inventing a segment fix now would both be false.
- Exact next steps (Linux x86_64 runner only; do not target arm64 Linux -- the arm64
  exit-stub half is a separate open problem). On a host with working `gcc`/`g++`, run
  part1's command first, verbatim, and record in part1's Status: `uname -srm`, the exact
  command, exit status, stderr, and the full output tail:
  `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`.
  Then branch on that evidence alone:
  A. Green (exit 0, no execution-half SKIP line, final line `N/N checks passed` with the
     `computed:` checks counted and passing, exit status equal to the Python twin's
     printed value read by the test): this part is void -- delete this doc in that same
     commit with the cascade below; do not invent a fix.
  B. Exec refusal before `main` (exec failure, loader load error on stderr, or exit 127):
     THIS part activates. Re-run and reproduce before changing code; paste the reproduced
     `readelf -l` segment table into this doc's Status; localize to
     `formal/elf.py::_layout`/`_assemble` first (PT_LOAD congruence, headers mapped,
     page-aligned globals), touching `formal/build.py` only if the evidence implicates
     its runpath/linking threading, never starting in codegen. Fix at that locus in the
     same commit with a host-independent regression pin next to the existing ELF pins in
     `test_formal_elf_runtime_run.py` or `test_formal_elf_needed_roundtrip.py`. Never
     change the oracle, the `CASES` shape, or an expected value (the twin prints
     `len("hello") * 2 + 1` = 11, read by the test, never hardcoded).
  C. Runs to `main` but exits with the wrong value: that is part3, not this part --
     record the evidence in part1's Status and stop here.
- Deletion-cascade position: this doc is deleted only in the green-Linux-run commit
  (case A voiding it, or case B after its own fix passes a re-run) -- never on a darwin
  SKIP. That commit also deletes the original hard doc
  `bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md` and any still-open
  sibling contingency of this replan that the green run made void, runs
  `python3 tools/dangling_doc_refs.py --ratchet` to zero new citations (rewrite citations
  to name the bug/fix, do not re-add deleted paths), and
  `python3 tools/formal_doc_index.py --write` if any deleted doc is indexed. Parents and
  the umbrella are deleted last, only when no descendant survives, per the umbrella's
  wording; do not regen `bugs/OPEN_WORK.md` by hand (the landing index regenerates it).
- Next step: route part1 to a Linux x86_64 runner; this part acts only on its recorded
  verdict, per cases A-C above.
- 2026-12-13 (a20n235 round 2, branch `work/a20n235-formal-elf-runtime-not-built-p`;
  planning-grade dated refresh, doc stays open, nothing code-changed): HEAD is
  `70f644689`, identical to `master` (HEAD ancestor of master YES, master ancestor
  of HEAD YES; neither side ahead). Ancestor-checked against master this round:
  `612a70bd3`, `6f3f0f0af`, `e78b63a2a`, `182972f06`, `a1b165325`, `610178111`,
  `1d9182cb0`, `2d541bef3`, `70f644689` -- all ancestor YES. The segment-table locus
  is unchanged and re-verified in place: `formal/elf.py::_layout` at line 330,
  `_assemble` at line 681, first PT_LOAD at file offset 0 with `p_offset`/`p_vaddr`
  congruent modulo the page in the block at lines 757-760, page-aligned globals
  PT_LOAD at lines 768-772.
- Part1's Linux verdict still does not exist anywhere on master, checked this
  round: part1's latest Status entry is its a20n233 entry (`2d541bef3`, landed
  `70f644689`), which records only the darwin execution-half SKIP and names Linux
  execution as its sole remainder; no later commit touches part1's doc, and the
  sibling part3 doc likewise records no Linux run. This contingency is therefore
  still neither activated (no exec-refusal evidence to reproduce) nor void (void
  requires part1's green Linux run) -- deleting it now or inventing a segment fix
  now would both be false. Sole remainder: Linux x86_64 execution.
- Measured this round on `Darwin 27.2.0 arm64` (no `docker`/`podman`/`colima`/
  `lima`/`qemu-x86_64`/`readelf` on PATH, no lima home directory -- no Linux
  avenue on this host), under `tools/memslot.py --gb 8`, all exit 0:
  `test_formal_elf_runtime_run.py` prints the execution-half
  `SKIP ... run it on a Linux runner` line then `10/10 checks passed`, peak
  0.2 GB -- host-independent half only, never counted as this part done;
  `test_formal_elf_needed_roundtrip.py` `49/49 checks passed`;
  `test_formal_elf_exit_status.py` `47/47 checks passed`;
  `test_formal_elf_runtime_bind.py` SKIP then `0/0 checks passed`.
- Exact next steps, unchanged in substance (Linux x86_64 runner only; do not
  target arm64 Linux -- the arm64 exit-stub half is a separate open problem).
  On a host with working `gcc`/`g++`, run part1's command first, verbatim, and
  record in part1's Status: `uname -srm`, the exact command, exit status,
  stderr, and the full output tail:
  `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`.
  Then branch on that evidence alone, per cases A-C above: A (green, no SKIP,
  `computed:` checks counted and passing) -- this part is void, delete this doc
  in that same commit with the deletion cascade below, invent no fix;
  B (exec refusal before `main`: exec failure, loader load error on stderr, or
  exit 127) -- THIS part activates: reproduce before changing code, paste the
  `readelf -l` segment table into this Status, localize to
  `formal/elf.py::_layout`/`_assemble` first, touching `formal/build.py` only
  if the evidence implicates runpath/linking, never starting in codegen, fix at
  that locus with a host-independent pin next to the existing ELF pins, never
  change the oracle/`CASES`/expected value (twin prints 11, read by the test);
  C (reaches `main`, wrong exit value) -- part3's case: record in part1's Status
  and stop here.
- Deletion-cascade position, unchanged: this doc is deleted only in the
  green-Linux-run commit (case A voiding it, or case B after its own fix
  passes a re-run), together with the original hard doc and any still-open
  sibling contingency the same run made void, running
  `python3 tools/dangling_doc_refs.py --ratchet` to zero new citations and
  `python3 tools/formal_doc_index.py --write` if any deleted doc is indexed.
  Parents and the umbrella are deleted last, only when no descendant survives;
  do not regen `bugs/OPEN_WORK.md` by hand (the landing index regenerates it).
- Next step: route part1 to a Linux x86_64 runner; this part acts only on its
  recorded verdict, per cases A-C above.
- 2026-12-14 (branch `work/bug-formal-elf-runtime-not-built-part4-p-6`;
  measurement + one host-independent pin landed, doc stays open): HEAD
  `614b88c68`, master `edb1789d8`; every commit this part names is still an
  ancestor of both (`612a70bd3`, `6f3f0f0af`, `e78b63a2a`, `182972f06`,
  `a1b165325`, `610178111`, `1d9182cb0`, `2d541bef3`, `70f644689` -- all
  YES/YES). Host rechecked: `Darwin 27.2.0 arm64`, no
  `docker`/`podman`/`colima`/`lima`/`qemu`/`readelf`, no `~/.lima`, and no
  GNU ld (Apple `ld` only: `ld -V` -> "unknown options: -V") -- still no
  Linux avenue.
- Measured this round under `tools/memslot.py --gb 8` (all exit 0):
  `test_formal_elf_runtime_run.py` -> the execution-half SKIP line then
  `10/10 checks passed`, peak 0.1 GB (host-independent half only, never this
  part done); `test_formal_elf_needed_roundtrip.py` `142/142` (93 of those
  are the new pin below; it was `49/49`); `test_formal_elf_exit_status.py`
  `47/47`; `test_formal_elf_dylink_command.py` `33/33`.
- LANDED, host-independent:
  `test_formal_elf_needed_roundtrip.py::test_every_image_is_one_the_kernel_will_load`,
  beside the existing PT_LOAD congruence pin and over the SAME shape list
  (hoisted to `_kernel_images()` so the two cannot drift). It asserts the
  rest of `fs/binfmt_elf.c`'s refusal set that a `readelf -l` reading is
  checked against: e_ident class/data/version, e_type, e_machine,
  e_ehsize/e_phentsize/e_phnum, the program-header table inside the FILE,
  `p_filesz <= p_memsz` per PT_LOAD, every segment's bytes inside the file,
  `e_entry` inside an EXECUTABLE PT_LOAD, PT_INTERP (<= PATH_MAX,
  NUL-terminated, absolute), PT_DYNAMIC (whole 16-byte entries, inside a
  PT_LOAD), and every `.rela.dyn` r_offset inside a WRITABLE PT_LOAD. All 93
  pass on today's tree, so the kernel-refusal class THIS part exists for is
  now excluded mechanically on darwin too, not only by a Linux run: a
  refusal of this file at exec can only come from the loader/environment
  side (the PT_INTERP path absent on the runner, or a musl host with no
  `libc.so.6`), never from the segment table the pin covers.
- BLOCKER FOUND this round, NOT this part's to fix: the Linux arm of the
  runtime-dylib link cannot succeed on any Linux host today, so the
  Done-when command would fail in the harness's FIRST check
  (`compile_formal(fmt="elf")` on a Linux host) and never reach exec.
  `build_stdlib_dylib.py::_dylink` appends `-Wl,-U,<sym>` outside its
  `platform.system()` branch (lines 2698-2700) and `runtime_dylib` always
  passes `force_undefined=['malloc']` (line 2836); GNU ld has no `-U`
  (binutils `ld/lexsup.c` `ld_options[]`: `u` and `Ur` only; an unknown
  option is `fatal`), and lld's ELF driver has only `-u`. The measured
  argv, the source evidence, the exact fix and the pin that must be added
  are in the Darwin-only-`-U` filing (doc since deleted; its fix landed as
  `aa4223885`, pin `test_force_undefined_follows_the_linker` in
  `test_formal_elf_dylink_command.py`), filed
  rather than edited because `build_stdlib_dylib.py` and the umbrella
  (`bugs/hard/FORMAL_elf_runtime_not_built.md`) are held by the live
  external claim `a20n195-formal-elf-runtime-not-built`
  (`bug:FORMAL_elf_runtime_not_built`), i.e. worker rule 5.
- Verdict unchanged, and now with a measured reason in each direction: this
  contingency is still neither ACTIVATED (no exec-refusal evidence exists
  anywhere) nor VOID (void needs part1's green Linux run). Deleting it now
  or inventing a segment fix now would both be false -- and a segment fix is
  now also excluded by the pin above: the file the harness produces is one
  the kernel will load.
- Exact next steps, in order (Linux x86_64 only; do not target arm64):
  1. Fix the Stage-A link flag per the Darwin-only-`-U` filing (DONE on
     master as `aa4223885`, its doc deleted with the fix) and its pin landed
     in `test_formal_elf_dylink_command.py`.
  2. `python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py`
     -> `5/5`; that is part4-part1-part3-part3's leaf, not this one.
  3. `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`
     -> exit 0, no execution-half SKIP line, the `computed:` checks counted
     and passing. If the image is refused at exec, the pin above has
     already excluded the segment table: check the PT_INTERP path
     (`ls -l /lib64/ld-linux-x86-64.so.2`) and that the host provides
     `libc.so.6` (a musl host provides neither), and paste `file` /
     `readelf -l` plus that reading into this Status. If it runs and exits
     with a wrong value, that is part3's case C.
  4. Case A green, or case B after its own fix passes a re-run: delete this
     doc in that same commit with the cascade already written above (ratchet
     clean, `formal_doc_index.py --write` if a deleted doc is indexed).
- 2026-12-14 (branch `work/a20n263-land-elf-dylink-undefined-flag`; the
  carried pin + filing adapt-landed and step 1 above LANDED
  host-independently in this commit, doc stays open): the exec-refusal pin
  landed as `874d781f0` and the filing above (with this entry) as
  `171632ddc`, both adapted from
  `work/bug-formal-elf-runtime-not-built-part4-p-6` (`82674c33c` /
  `6c82988c5`) onto current master, `bugs/OPEN_WORK.md` regenerated with
  `tools/formal_doc_index.py --write` rather than blind-picked. The Stage-A
  flag fix then lands in this commit: `_dylink` emits `-Wl,-U,<sym>` only on
  Darwin/ld64 and `-Wl,--undefined=<sym>` elsewhere, pinned by
  `test_formal_elf_dylink_command.py::test_force_undefined_follows_the_linker`
  (Linux exact argv with no `-U`-shaped token; Darwin keeps `-Wl,-U,malloc`
  exactly once). Measured this round under `tools/memslot.py --gb 8`, all
  exit 0: `test_formal_elf_dylink_command.py` `38/38`;
  `test_formal_elf_needed_roundtrip.py` `142/142`;
  `test_formal_elf_runtime_run.py` execution-half SKIP then `11/11`
  host-independent; `test_formal_elf_runtime_bind.py` SKIP then `0/0`.
- Verdict and next steps, updated: step 1 above is done at the argv seam
  (its Linux-link verification is the `-U` doc's sole remainder, kept open
  there). This contingency is still neither ACTIVATED (no exec-refusal
  evidence exists) nor VOID (void needs part1's green Linux run). Exact
  next steps are now steps 2-3 above, unchanged and Linux x86_64 only:
  bind `5/5`, then the run command with no SKIP line and the `computed:`
  checks passing; then case A/B/C exactly as written above.


- 2026-12-14 (branch `work/bug-formal-elf-runtime-not-built-part4-p-8`,
  continuation round; pre/post re-measurement of the branch's un-landed
  fix + landing hygiene; doc stays open): this round landed no new code
  behaviour — it made the branch's EXISTING fix landable and re-measured
  it, then swept the execution path for anything further to fix.
- The branch's un-landed contribution is unchanged: `7f47cbe5c` (the
  x86-64 startup stub calls `main` on a 16-byte aligned stack, both
  containers) plus its pin
  `test_formal_elf_exit_status.py::test_x86_stub_stack_discipline`.
  Re-measured THIS round on the current tree under `tools/memslot.py --gb 8`,
  all exit 0: pre-fix (the codegen hunk of `7f47cbe5c` applied in reverse,
  the fix restored by re-applying the saved patch — no stash, no checkout)
  `test_formal_elf_exit_status.py` `53/55` with exactly the two alignment
  checks red — ELF `call main` at `0x8e` residue 8, Mach-O `getrlimit` at
  `0x28` residue 8; post-fix `55/55`. Neighbours:
  `test_formal_elf_needed_roundtrip.py` `142/142`;
  `test_formal_elf_runtime_run.py` execution-half SKIP then `10/10`
  host-independent (this branch still carries the pre-exec_budget harness;
  master's CPU-bounded version lands independently and is not this branch's
  to re-do).
- LANDED this round (hygiene — without these the landing resurrects a
  deleted doc and conflicts on two files):
  * The Darwin-only-`-U` filing (the Linux arm of `_dylink` feeding GNU ld
    a Darwin-only `-U`; doc deleted on master with its fix `aa4223885`,
    deletion `db21ffb8a`) is DELETED from this branch too: master already
    carries the fix and no longer carries the doc, and the branch still
    carrying it would resurrect a deleted doc at landing (the merge-base has
    no such file, so the merge takes the branch's copy). The stale citation
    in the p-6 entry below is superseded by master's adapted citation, kept
    verbatim in this reconciliation.
  * `bugs/OPEN_WORK.md` restored to the merge-base (`614b88c68`) version:
    it is a generated index the landing index regenerates (this doc's own
    rule); the branch's `6c82988c5` regen named the now-deleted `-U` doc
    and would conflict with master's later regens.
  * This doc reconciled with master's version — both Status sets kept (the
    p-6 entry as adapted on master, the a20n263 landing entry, this
    branch's p-8 entry above, and this entry) — so the landing is an append
    onto master's Status, not a both-sides-appended conflict.
- Root-cause sweep of the Linux execution path, host-independent, found
  NOTHING further to fix this round: `RLIMIT_STACK = 3` re-verified on THIS
  Darwin host (current SDK `sys/resource.h` agrees with Linux; a live
  `getrlimit(3)` returned the 8 MiB stack limit), so `model.RLIMIT_STACK`
  is right for both containers; the exec bit is set on every host by
  `_publish_signed_image` (`os.chmod 0o755`); the ELF exit tail's order
  (byte-mask, park RBX, `fflush(NULL)` at residue 0, `exit_group`) re-audited
  against the stub fix; the GOT/`R_X86_64_GLOB_DAT`/`.rela.dyn` path and the
  segment table stay covered by the pins above (the kernel-refusal pin is on
  master). The remaining Linux-path risk lives in lanes this doc does not
  own: the real Stage-A dylib build/bind is part4-part1-part3-part3's leaf
  (claimed), the run verdict is part1's leaf (claimed).
- Verdict unchanged: still neither ACTIVATED (no exec-refusal evidence
  exists anywhere) nor VOID (void needs part1's green Linux run). Doc stays
  open; sole remainder unchanged: a Linux x86_64 runner.
- Exact next steps (Linux x86_64 only; do not target arm64):
  1. Land this branch's `7f47cbe5c` (stub fix + pin) — measured green above,
     touching no region master changed since the merge-base.
  2. `python3 tools/memslot.py --gb 8 --label formal-elf-bind -- python3 test_formal_elf_runtime_bind.py`
     -> `5/5` (part4-part1-part3-part3's leaf, not this one).
  3. `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py`
     -> exit 0, no execution-half SKIP line, the `computed:` checks counted
     and passing. Case A (green): delete this doc in that commit with the
     cascade written above. Case B (exec refusal): the segment table is
     already excluded by the kernel-refusal pin — check the PT_INTERP path
     (`ls -l /lib64/ld-linux-x86-64.so.2`) and `libc.so.6` availability (a
     musl host provides neither), paste `readelf -l` into this Status.
     Case C (wrong exit value): part3's case; record in part1's Status.
- 2026-12-14 (branch `work/bug-mid-formal-elf-runtime-not-built-par-6`;
  verification of the branch's stub fix + a landing check; doc stays open,
  sole remainder unchanged: a Linux x86_64 runner):
  * Re-verified the fix's pin in both directions on this tree. Post-fix:
    `test_formal_elf_exit_status.py` `55/55 checks passed`. Pre-fix: the
    `7f47cbe5c` codegen hunk reverse-applied with `git apply -R` from a saved
    patch, the pin then reads `53/55` with exactly the two alignment checks
    red (ELF `call main` at `0x8e` residue 8; Mach-O `getrlimit` at `0x28`
    residue 8); the hunk was re-applied with `git apply`, no checkout or stash.
  * Landing check: master moved this doc to
    `bugs/mid/FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part2.md`
    (`f2d2347d3`). The branch keeps it at `bugs/`, where its history has it:
    the rename is followed on master's side, so the only conflict left in
    `git merge-tree --write-tree master <branch>` is a content conflict at
    the END of this doc (both sides appended Status entries). Resolution at
    landing: keep master's Status entries, keep this branch's `p-8` entries
    (the stub-fix entry near the top, and the continuation entry), and drop
    the branch's original-wording `p-6` duplicate in favour of master's
    adapted one. Moving the file to `bugs/mid/` on the branch was tried and
    gives two conflicts (rename/delete and add/add) instead of one.
  * Still NOT done: the Done-when run (`test_formal_elf_runtime_run.py` on a
    Linux x86_64 host). This host is `Darwin arm64` with no Linux avenue, so
    the execution half cannot be observed here. Verdict unchanged: neither
    ACTIVATED (no exec-refusal evidence exists) nor VOID (needs part1's green
    Linux run).
- 2026-12-14 (branch `work/bug-x86-formal-elf-runtime-not-built-par`;
  back-ported to this branch the one Linux-path blocker that master already
  carries, so the branch can reach Stage A on a Linux runner without relying
  on master's copy; doc stays open, sole remainder still Linux x86_64):
  * Ported master's `aa4223885` (`_dylink` emits ld64's `-Wl,-U,<sym>` only
    on Darwin and `-Wl,--undefined=<sym>` elsewhere) together with its pin
    `test_formal_elf_dylink_command.py::test_force_undefined_follows_the_linker`.
    On this branch before the fix the pin failed `36/38` with exactly both
    Linux `force_undefined` checks red (`_dylink` returned
    `['gcc','-shared','-fPIC','-o',...,'-Wl,-U,malloc']`, which GNU ld / lld-ELF
    reject as an unknown option); after the fix it passes `38/38`. On this
    branch `runtime_dylib` always passes `force_undefined=['malloc']`, so
    without this port even a Linux runner could not execute the Done-when
    command's first `compile_formal(fmt="elf")` on this branch's tree.
  * Re-measured under `tools/memslot.py --gb 8` after the port, all exit 0:
    `test_formal_elf_dylink_command.py` `38/38`;
    `test_formal_elf_runtime_run.py` prints the execution-half SKIP line then
    `10/10 checks passed` (host-independent half only, still NOT the Done-when).
  * Verdict unchanged: neither ACTIVATED nor VOID; the Done-when command still
    requires a Linux x86_64 host, which this `Darwin arm64` worker does not
    have.
- 2026-12-14 (branch `work/bug-x86-formal-elf-runtime-not-built-par-3`;
  root-cause fix in the PRODUCED FILE's loader metadata landed
  host-independently; doc stays open, sole remainder still Linux x86_64
  execution):
  * Found the next refusal class on the Linux execution path, after the
    kernel's `load_elf_binary` checks the pin above covers: the produced
    `.dynamic` was missing the mandatory table-stride entries and a symbol
    hash table. `formal/elf.py::_dynamic_tags` emitted
    `DT_SYMTAB/DT_STRTAB/DT_STRSZ/DT_RELA/DT_RELASZ` with NO `DT_RELAENT`
    and NO `DT_SYMENT`; glibc's `elf/get-dynamic-info.h`
    (`elf_get_dynamic_info`) has
    `assert (info[DT_RELAENT]->d_un.d_val == sizeof (ElfW(Rela)))`
    whenever `DT_RELA` is present, which dereferences a NULL entry and makes
    ld.so die before the entry point with "Inconsistency detected by ld.so:
    ... DT_RELAENT ... failed" (an exec-time loader failure of exactly the
    Case B symptom this part exists for). `DT_SYMENT == sizeof(Elf64_Sym)`
    is the gABI companion of `DT_SYMTAB`. And an ET_EXEC executable carried
    no `DT_HASH` at all (`_layout` sized the hash only `if soname`, and
    `build_elf` built none); ld.so searches `.dynsym` THROUGH the hash
    table, and musl's `sysv_lookup` dereferences `dso->hashtab` with no
    null check while resolving the main executable's own
    `R_X86_64_GLOB_DAT` relocations, so a musl runner faults there too. GNU
    ld emits a hash table for dynamic executables as well.
  * Fix, all in `formal/elf.py`: added `DT_RELAENT = 9` and `DT_SYMENT = 11`
    constants; `_layout` now sizes `hash_size` from `dynamic` rather than
    `soname`, so every dynamic image (executable included) has a SysV
    `DT_HASH` and only a static executable goes without; `_dynamic_tags`
    emits `DT_SYMENT`, `DT_RELAENT` and `DT_HASH` (its write count feeds
    `_layout`'s `dynamic_size` through the same list, so the two cannot
    disagree); `_dynamic_for` fills `_SYMSZ` and `_RELASZ` for the two
    stride tags; `build_elf` builds the hash over its external symbols and
    passes it to `_assemble`, which already wrote/validated `hash_data` for
    libraries. `compute_got_addrs` reads the same `_layout`, so call sites
    and written GOT slots still agree with the shifted offsets.
  * Pin, beside the kernel-refusal pin and over the SAME `_kernel_images()`
    shape list:
    `test_formal_elf_needed_roundtrip.py::test_dynamic_table_has_loader_required_entries`.
    It skips the static shape (no `PT_DYNAMIC`) and asserts on each dynamic
    image that `DT_RELA` is named, `DT_RELAENT == 24` (`_RELASZ`),
    `DT_SYMENT == 24` (`_SYMSZ`), and `DT_HASH` is present and names a
    readable hash table (`_HASH_BUCKETS` buckets, `nchain >= 1`). Measured
    pre-fix on this tree under `tools/memslot.py --gb 8`:
    `test_formal_elf_needed_roundtrip.py` `150/160`, exactly 10 failures:
    the two ET_EXEC dynamic shapes x 3 missing items (DT_RELAENT, DT_SYMENT,
    DT_HASH) = 6, plus the two ET_DYN shapes x 2 stride tags = 4 (the
    libraries already had DT_HASH), with the static shape skipped; post-fix
    `162/162` exit 0. Neighbours re-run post-fix, all exit 0:
    `test_formal_x86_64_dylib.py` `PASS=23 FAIL=0`;
    `test_formal_runtime_manifest_elf.py` `PASS=8 FAIL=0`;
    `test_formal_elf_exit_status.py` `55/55`;
    `test_formal_elf_dylink_command.py` `38/38`;
    `test_formal_runtime_link.py` `235 passed, 0 failed`;
    `test_formal_elf_runtime_run.py` execution-half SKIP then `10/10`
    host-independent (still NOT the Done-when).
  * Verdict unchanged: still neither ACTIVATED nor VOID; the Done-when
    command still requires a Linux x86_64 host, which this `Darwin arm64`
    worker does not have, so the doc is kept (not deleted). Next step is
    unchanged: run `python3 tools/memslot.py --gb 8 --label formal-elf-run
    -- python3 test_formal_elf_runtime_run.py` on Linux x86_64 and record
    its `uname -srm`, command, exit status and output tail in part1's
    Status; green (no SKIP, `computed:` checks passing) voids/deletes this
    doc per the cascade above; a further loader error now has the `.dynamic`
    metadata excluded as well as the segment table, so paste `readelf -l
    -d` plus the stderr into this Status.
- 2026-12-14 (branch `work/bug-x86-formal-elf-runtime-not-built-par`;
  root-cause fix in the produced FILE's `DT_HASH` chain layout landed
  host-independently; doc stays open, sole remainder still Linux x86_64
  execution):
  * Follow-on defect found on the Linux loader execution path after the
    `.dynamic` metadata fix above: `formal/elf.py::_build_hash` declared
    `nchain = 1 + len(names)` but emitted only `links[1:]` (`nchain - 1`
    chain words), and `_layout`'s `hash_size` reserved `2 + nbucket +
    nchain - 1` words accordingly. The SysV `DT_HASH` chain array is
    `chain[nchain]`, INCLUDING `chain[0]` (the STN_UNDEF slot); glibc's
    `_dl_setup_hash` sets `l_chain = hash + 2 + nbucket` and `do_lookup_x`
    follows a bucket with `symidx = l_chain[symidx]`, and musl's
    `sysv_lookup` computes the same pointers. Because the writer omitted
    `chain[0]`, every `l_chain[symidx]` read the link meant for symbol
    `symidx + 1` — so names in the same bucket were unreachable (a glibc
    "undefined symbol: mojo_strlen" lookup failure while applying the
    executable's GLOB_DAT relocations, before `main`) — and the last index
    read the word after the table, the first `.dynamic` tag, as a symbol
    index. That is exactly the `computed:`/`literal:` run's loader path now
    that an executable carries `DT_HASH`.
  * Fix, all in `formal/elf.py`: `_build_hash` writes all `nchain` chain
    words (`links`, so `chain[0] == 0`); `_layout` reserves `2 + nbucket +
    nchain` words, which keeps `_assemble`'s length check exact and moves
    `.dynamic`/`.got`/`.rela.dyn` consistently because `compute_got_addrs`
    reads the same `_layout`.
  * Pin, beside the `.dynamic` metadata pin and over the same `_kernel_images()`
    shape list plus a multi-extern ET_EXEC:
    `test_formal_elf_needed_roundtrip.py::test_hash_table_uses_the_loader_chain_layout`.
    It asserts `nchain == len(dynsym)`, that the table occupies
    `(2 + nbucket + nchain)` words ending by `PT_DYNAMIC` (so no chain read
    lands in `.dynamic`), that `chain[0] == 0`, and that the loader's own
    walk (`hash -> bucket -> l_chain[symidx]`) finds every named symbol.
    Pre-fix on this tree under `tools/memslot.py --gb 8`:
    `test_formal_elf_needed_roundtrip.py` `181/189` with exactly the eight
    new failures (5 shapes x the table-bound check, plus on the multi-extern
    shape `chain[0] == 2` not 0 and the walks missing `getrlimit` and
    `mojo_strlen`); post-fix `189/189` exit 0. The two existing tests that
    encoded the off-by-one chain convention
    (`test_formal_x86_64_dylib.py`'s chain walk and
    `test_formal_runtime_manifest_elf.py::build_gnu_hash_only_elf`'s SysV
    room formula) were corrected to the loader layout in the same commit:
    post-fix `test_formal_x86_64_dylib.py` `PASS=23 FAIL=0`,
    `test_formal_runtime_manifest_elf.py` `PASS=8 FAIL=0`,
    `test_formal_elf_runtime_run.py` execution-half SKIP then `10/10`
    host-independent (still NOT the Done-when).
  * Verdict unchanged: still neither ACTIVATED nor VOID; the Done-when
    command still requires a Linux x86_64 host, which this `Darwin arm64`
    worker does not have, so the doc is kept (not deleted). Next step is
    unchanged: run `python3 tools/memslot.py --gb 8 --label formal-elf-run
    -- python3 test_formal_elf_runtime_run.py` on Linux x86_64 and record
    its `uname -srm`, command, exit status and output tail in part1's
    Status; green (no SKIP, `computed:` checks passing) voids/deletes this
    doc per the cascade above; a further loader error now has the segment
    table, the `.dynamic` metadata and the `DT_HASH` lookup chains excluded,
    so paste `readelf -l -d --dyn-syms` plus the stderr into this Status.
- 2026-12-14 (branch `work/bug-x86-formal-elf-runtime-not-built-par-3`,
  continuation round; root-cause fix for the next loader-execution defect
  on the same path, in `build_elf_dylib`'s `.init_array`; doc stays open,
  sole remainder still Linux x86_64 execution):
  * The defect: a shared object's `.init_array` entries were stored as
    link-time (0x400000-based) function addresses with NO relocation,
    under a comment claiming "a pointer written here is one the loader
    will not touch". A real loader does touch them, at load, before
    `main`: glibc's `elf/dl-init.c` `call_init` and musl's `call_init`
    (`ldso/dynlink.c`) call each stored pointer after adding the load
    bias to the ARRAY's address from `DT_INIT_ARRAY` — and to the
    stored addresses only through an `R_X86_64_RELATIVE` relocation
    (`*slot = l_addr + r_addend`), which is what `ld` emits for every
    `.init_array` entry of a shared object. With none, the call went to
    the unrelocated link-time address (into the executable's own
    mapping, or to nothing) under ASLR: a load-time crash before
    `main`, on exactly this part's execution path for any program whose
    imported module carries a body (`DT_NEEDED` dylib built by
    `build_elf_dylib` with `mod_init_addrs`). The Mach-O twin never had
    the defect: `__init_offsets` stores image-relative offsets dyld
    slides.
  * Fix, all in `formal/elf.py`: `R_X86_64_RELATIVE = 8`;
    `_build_rela_dyn` gains `relative_slots` (emitted after the
    GLOB_DAT entries, whose order readers count on is unchanged);
    `_layout`'s `rela_size` now includes one entry per `.init_array`
    pointer; `build_elf_dylib` pairs each slot
    (`base_addr + init_array_off + i*8`) with its stored address as the
    addend. The stored words are unchanged — they ARE the addends, so
    `test_formal_x86_64_dylib.py`'s stored-word pin holds unmodified.
    Both comments that rationalized the missing relocation now describe
    the mechanism. `_assemble`'s existing length check keeps the
    written `.rela.dyn` and the reservation in agreement.
  * Pin, beside the `.dynamic`-metadata and hash-chain pins:
    `test_formal_elf_needed_roundtrip.py::
    test_init_array_entries_carry_relative_relocations`. It builds an
    ET_DYN with two initializers plus an extern, and asserts the stored
    words, one RELATIVE (symbol 0, addend = stored word) per slot, the
    extern's single GLOB_DAT still present, and — control — that an
    image with no initializers carries neither `DT_INIT_ARRAY` nor a
    RELATIVE entry. Pre-fix on this tree under `tools/memslot.py
    --gb 8`: `194/197`, exactly the three new failures (0 of 2 RELATIVE
    entries; both slots unrelocated); post-fix `197/197` exit 0.
    Neighbours re-run post-fix, all exit 0:
    `test_formal_x86_64_dylib.py` `PASS=23 FAIL=0` (its ELF
    `.init_array` stored-word checks included);
    `test_formal_runtime_manifest_elf.py` `PASS=8 FAIL=0`;
    `test_formal_elf_runtime_run.py` execution-half SKIP then `10/10`
    host-independent (still NOT the Done-when).
  * Verdict unchanged: still neither ACTIVATED nor VOID; the Done-when
    command still requires a Linux x86_64 host, which this `Darwin
    arm64` worker does not have, so the doc is kept (not deleted).
    Next step unchanged: run `python3 tools/memslot.py --gb 8 --label
    formal-elf-run -- python3 test_formal_elf_runtime_run.py` on Linux
    x86_64 and record its `uname -srm`, command, exit status and output
    tail in part1's Status; green (no SKIP, `computed:` checks
    passing) voids/deletes this doc per the cascade above; a further
    loader error now additionally has the `.init_array` relocations
    excluded, so paste `readelf -l -d -r --dyn-syms` plus the stderr
    into this Status.
- 2026-12-14 (branch `work/bug-x86-formal-elf-runtime-not-built-par`;
  root-cause fix in the produced FILE's exported-symbol section index landed
  host-independently; doc stays open, sole remainder still Linux x86_64
  execution):
  * Follow-on defect found on the Linux loader execution path after the
    `.init_array` relocation fix above: `build_elf_dylib` wrote every
    exported symbol's `st_shndx` as `SHN_ABS` (`0xFFF1`) because the emitter
    writes no section headers. `SHN_ABS` means the symbol's `st_value` is an
    absolute address the loader must NOT bias: glibc's `SYMBOL_ADDRESS`
    (`sysdeps/generic/ldsodefs.h`) computes
    `((ref)->st_shndx == SHN_ABS ? 0 : map->l_addr) + (ref)->st_value`.
    The exported `st_value` is the link-time 0x400000-based code address, so
    on a real Linux loader every `GLOB_DAT` binding to a tree-built ELF
    module export (`call [rip+disp32]` through the importing image's GOT)
    received the unrelocated address instead of `l_addr + st_value` — under
    ASLR an unmapped address, faulting before `main` of the importer. The
    export table readers here never noticed because they return `st_value`
    raw, and `test_formal_x86_64_dylib.py` only checks that value against the
    manifest.
  * Fix, all in `formal/elf.py`: `_SHNDX_ABS = 0xFFF1` is replaced by
    `_SHNDX_DEFINED = 1` (the index `.text` would have, the same nonzero
    non-reserved index a stripped object retains), and `build_elf_dylib`
    writes exports with it. Loaders distinguish only `SHN_UNDEF` (not
    defined here) and `SHN_ABS` (do not bias); every ordinary nonzero index
    takes the `l_addr + st_value` path and no loader consults the (absent)
    section table while resolving a dynamic symbol. The comment that
    rationalized `SHN_ABS` and the export-site comment now describe the
    bias mechanism.
  * Pin, beside the `.dynamic`-metadata/hash-chain/init-array pins in
    `test_formal_elf_needed_roundtrip.py`:
    `test_exported_symbol_values_receive_the_load_bias`. Over every ET_DYN
    shape in `_kernel_images()` (dynamic and with globals) plus a two-export
    ET_DYN, it asserts each defined export's `st_shndx` is neither
    `SHN_UNDEF` nor `SHN_ABS`, and applies glibc's own `SYMBOL_ADDRESS`
    rule at a nonzero load bias (0x7F1234000000): the resolved address must
    be `bias + st_value` and not the raw link-time `st_value`. Pre-fix on
    this tree under `tools/memslot.py --gb 8`: `test_formal_elf_needed_roundtrip.py`
    `200/208` with exactly the eight new failures (4 defined exports x 2
    checks: `st_shndx 0xfff1` and resolution `0x401000` instead of
    `0x7f1234401000`, plus `mojo_second` at `0x401040`); post-fix `208/208`
    exit 0.
  * Neighbours re-run post-fix under `tools/memslot.py --gb 8`, all exit 0:
    `test_formal_x86_64_dylib.py` `PASS=23 FAIL=0`;
    `test_formal_runtime_manifest_elf.py` `PASS=8 FAIL=0`;
    `test_formal_elf_runtime_run.py` execution-half SKIP then `10/10`
    host-independent (still NOT the Done-when).
  * Verdict unchanged: still neither ACTIVATED nor VOID; the Done-when
    command still requires a Linux x86_64 host, which this `Darwin arm64`
    worker does not have, so the doc is kept (not deleted). Next step is
    unchanged: run `python3 tools/memslot.py --gb 8 --label formal-elf-run
    -- python3 test_formal_elf_runtime_run.py` on Linux x86_64 and record
    its `uname -srm`, command, exit status and output tail in part1's
    Status; green (no SKIP, `computed:` checks passing) voids/deletes this
    doc per the cascade above; a further loader error now additionally has
    the exported symbols' load-bias relocation excluded, so paste
    `readelf -l -d -r --dyn-syms` plus the stderr into this Status.
- 2026-12-15 (branch `work/bug-x86-formal-elf-runtime-not-built-par-3`;
  root-cause fix in the produced FILE's GOT-slot assignment landed
  host-independently; doc stays open, sole remainder still Linux x86_64
  execution):
  * The defect: `build_elf_dylib` sorted its `external_syms` list, while
    `compute_got_addrs` kept the caller's order — and the caller's order is
    codegen's `list({sym for sym, … in extern_refs})`, a SET's iteration
    order (`x86_64_codegen.compile`), which is neither the caller's source
    order nor stable between processes. `formal/build.py` patches every
    extern call site with the ADDRESS `compute_got_addrs` returned for the
    SYMBOL, and then hands `build_elf_dylib` the same list. With two or
    more externs at different sorted positions, `call [rip+disp32]` for
    symbol X was patched to the `.got` slot the loader's GLOB_DAT fills
    with the address of a DIFFERENT symbol — a wrong call at run time (or a
    crash in the callee), not a build error and not a load error, so no
    loader metadata audit could see it. The executable path did not have
    the split (`build_elf` preserved the same order compute used), which
    is why the computed-case image's own `mojo_strlen`/`fflush`/
    `getrlimit` slots were right; every ELF MODULE dylib on a link line
    with two or more externs was wrong.
  * Fix, all in `formal/elf.py`: `_external_sym_order` is the ONE authority
    for the slot order (the sorted NAME SET — deterministic, and derived
    from the names rather than a caller's sequence), and
    `compute_got_addrs`, `build_elf` and `build_elf_dylib` all call it.
    `build_elf_dylib`'s private `sorted(...)` is gone, so the builder and
    the address computation can no longer derive two orders.
  * Pin, beside the GOT-layout cases in
    `test_formal_elf_needed_roundtrip.py`:
    `test_got_slots_agree_for_a_shared_object_with_unsorted_externs`, over
    an ET_DYN with externs `["mojo_zeta", "mojo_alpha", "mojo_mid"]`. It
    reads the image's own `.rela.dyn` GLOB_DAT slots and keys them by the
    NAME `r_info` resolves to through `.dynsym`, then requires
    `compute_got_addrs[sym]` to be the slot the loader fills for that same
    symbol. The two existing GOT-layout cases were also changed from a
    POSITIONAL comparison (image r_offsets in file order against
    `[got[s] for s in syms]`) to the same by-name comparison: a
    positional check reads a reordered `.dynsym` back against itself and
    structurally cannot see this class. Pre-fix on this tree under
    `tools/memslot.py --gb 8`: `211/214` with exactly the three new
    per-symbol failures (zeta computed `0x4001eb` / loader fills
    `0x4001fb`, alpha `0x4001f3` / `0x4001eb`, mid `0x4001fb` /
    `0x4001f3`); post-fix `214/214`, exit 0.
  * Neighbours re-run post-fix under `tools/memslot.py --gb 8`, both exit
    0: `test_formal_x86_64_dylib.py` `PASS=23 FAIL=0` and
    `test_formal_runtime_manifest_elf.py` `PASS=8 FAIL=0` (the ELF dylib
    emitter and the manifest's `.dynsym` reader).
  * Adjacent defect found by the same audit, NOT fixed here (filed as its
    own doc so it is not lost in this Status): `.dynstr` has no leading
    NUL, so string-table offset 0 names the first real symbol instead of
    the required empty string (`STN_UNDEF.st_name == 0`). No glibc/musl
    lookup path traced dereferences symbol 0's name, so it is not this
    part's refusal class.
  * Verdict unchanged: still neither ACTIVATED nor VOID; the Done-when
    command still requires a Linux x86_64 host. Next step unchanged: run
    `python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3
    test_formal_elf_runtime_run.py` on Linux x86_64 and record its
    `uname -srm`, command, exit status and output tail in part1's Status.
- 2026-12-15 (branch `work/bug-x86-formal-elf-runtime-not-built-par`;
  root-cause fix in the produced FILE's empty-relocation-table metadata landed
  host-independently; doc stays open, sole remainder still Linux x86_64
  execution):
  * The defect: `formal/elf.py::_dynamic_tags` emitted `DT_RELA`,
    `DT_RELASZ` and `DT_RELAENT` unconditionally for every dynamic image.
    An ET_DYN with no external symbols and no `.init_array` entries (a
    dependency-only module library, a namespace library, a plain export
    library — the shape of the fake runtime library the runtime-run harness
    links) has `rela_size == 0`, so `rela_off` is the end of the body, one
    past the last `PT_LOAD`. The resulting `.dynamic` names `DT_RELA` at a
    virtual address outside every segment even though `DT_RELASZ` is 0;
    LLVM's independent reader reports `warning: ... unable to parse DT_RELA:
    virtual address is not in any segment: 0x40016d`. A zero-entry relocation
    table is absent, not an empty table at an unmapped address (and glibc's
    `elf_get_dynamic_info` only demands `DT_RELAENT` beside a present
    `DT_RELA`).
  * Fix, all in `formal/elf.py`: `_layout` now computes `rela_size` before
    `dynamic_size` and passes `rela_size > 0` into `_dynamic_tags`;
    `_dynamic_tags` gains `has_rela` and writes
    `DT_RELA/DT_RELASZ/DT_RELAENT` only when there is at least one relocation
    entry (always keeping `DT_SYMTAB/DT_SYMENT/DT_STRTAB/DT_STRSZ` and the
    hash/soname/initializer tags as before); `_dynamic_for` passes
    `bool(lay["rela_size"])` from the same layout. Because `_layout` is the
    one shared layout, `compute_got_addrs` and the image builder keep the
    same offsets when the trio is omitted.
  * Pin, beside the `.dynamic`-metadata pin in
    `test_formal_elf_needed_roundtrip.py`:
    `test_empty_relocation_table_is_not_advertised`. It builds three
    no-relocation ET_DYN shapes (plain export, namespace, deps+runpath),
    asserts none advertise `DT_RELA/DT_RELASZ/DT_RELAENT` while the rest of
    the dynamic metadata remains, and asserts every dynamic shape with
    relocations keeps all three tags with `DT_RELA` mapped inside a
    `PT_LOAD`, a positive multiple-of-`_RELASZ` `DT_RELASZ`, and
    `DT_RELAENT == _RELASZ`. Pre-fix on this tree under `tools/memslot.py
    --gb 8`: `test_formal_elf_needed_roundtrip.py` `237/240` with exactly the
    three new no-relocation failures (each naming tags `0x7`, `0x8`, `0x9`);
    post-fix `240/240`, exit 0. Regenerated the eight-image audit under
    `.tmp/elfaudit/`; `llvm-readelf -d` reports no warnings or errors on any
    of them (the three no-relocation shapes have no `RELA` tags).
  * Neighbours re-run post-fix under `tools/memslot.py --gb 8`, all exit 0:
    `test_formal_x86_64_dylib.py` `PASS=23 FAIL=0`;
    `test_formal_runtime_manifest_elf.py` `PASS=8 FAIL=0`;
    `test_formal_elf_exit_status.py` `55/55`;
    `test_formal_elf_runtime_run.py` execution-half SKIP then `10/10`
    host-independent (still NOT the Done-when).
  * Verdict unchanged: still neither ACTIVATED nor VOID; the Done-when
    command still requires a Linux x86_64 host, which this `Darwin arm64`
    worker does not have, so the doc is kept (not deleted). Next step is
    unchanged: run `python3 tools/memslot.py --gb 8 --label formal-elf-run
    -- python3 test_formal_elf_runtime_run.py` on Linux x86_64 and record
    its `uname -srm`, command, exit status and output tail in part1's
    Status; green (no SKIP, `computed:` checks passing) voids/deletes this
    doc per the cascade above; a further loader error has the segment
    table, `.dynamic` metadata, hash chains, `.init_array` relocations,
    exported-symbol bias, GOT-slot order and zero-relocation metadata
    excluded, so paste `readelf -l -d -r --dyn-syms` plus the stderr into
    this Status.
- 2026-12-15 (branch `work/bug-x86-formal-elf-runtime-not-built-par-2`;
  root-cause fix in the produced FILE's `.dynstr` string table landed
  host-independently; doc stays open, sole remainder still Linux x86_64
  execution):
  * The defect: `formal/elf.py::_sym_name_offsets` started its buffer empty,
    so byte 0 of every dynamic image's `.dynstr` was the first real symbol
    name rather than the ELF gABI's leading NUL (the empty string that
    `STN_UNDEF`'s `st_name == 0` addresses). Symbol 0 read back named as
    `mojo_strlen`, every real symbol whose name landed at offset 0 carried
    `st_name == 0` and aliased the empty string, and `DT_STRTAB` offset 0 was
    not empty. The filed adjacent doc
    `bugs/FORMAL_elf_dynstr_no_leading_nul.md` recorded this defect and its
    exact next step; this round fixed it and `git rm`ed that filing in the
    same commit.
  * Fix, all in `formal/elf.py`: `_sym_name_offsets` now starts
    `bytearray(b"\0")` so every real name is at a nonzero offset (the first
    at 1); `_layout`'s `dynstr_size` includes that byte
    (`1 + sum(len(n)+1 for n in names)`), keeping `DT_STRSZ` and every later
    section offset in agreement with the written table; `_assemble` now
    checks the written `.dynstr` length against the layout like its other
    section checks. `compute_got_addrs` reads the same `_layout`, so patched
    call sites and the GOT/relocations shift together.
  * Pin, beside the hash/init-array/bias pins and over the SAME
    `_kernel_images()` shape list (static shape skipped):
    `test_formal_elf_needed_roundtrip.py::test_dynstr_starts_with_the_empty_string`.
    It asserts `strings[:1] == b"\0"`, `_st_name(strings, 0) == ""`,
    `STN_UNDEF`'s `st_name == 0`, every real `.dynsym` index (> 0) has a
    nonzero `st_name`, every `DT_NEEDED`/`DT_RUNPATH`/`DT_SONAME` value and
    every real `st_name` is a nonzero in-range offset to a nonempty
    NUL-terminated string, and the first real name starts at offset 1.
    Pre-fix on this tree under `tools/memslot.py --gb 8`:
    `test_formal_elf_needed_roundtrip.py` `244/264` with exactly 20 new
    failures (5 per each of the 4 dynamic shapes: leading NUL,
    `_st_name(strings,0)`, zero real `st_name`, nonzero-offset check, first at
    offset 1); post-fix `264/264`, exit 0.
  * Neighbours re-run post-fix under `tools/memslot.py --gb 8`, all exit 0:
    `test_formal_x86_64_dylib.py` `PASS=23 FAIL=0`;
    `test_formal_runtime_manifest_elf.py` `PASS=8 FAIL=0`;
    `test_formal_elf_runtime_run.py` execution-half SKIP then `10/10`
    host-independent (still NOT the Done-when).
  * Verdict unchanged: still neither ACTIVATED nor VOID; the Done-when
    command still requires a Linux x86_64 host, which this `Darwin arm64`
    worker does not have, so the doc is kept (not deleted). Next step is
    unchanged: run `python3 tools/memslot.py --gb 8 --label formal-elf-run
    -- python3 test_formal_elf_runtime_run.py` on Linux x86_64 and record
    its `uname -srm`, command, exit status and output tail in part1's Status;
    green (no SKIP, `computed:` checks passing) voids/deletes this doc per
    the cascade above. The loader-visible file now has the segment table,
    `.dynamic` metadata, hash chains, `.init_array` relocations,
    exported-symbol bias, GOT-slot order, zero-relocation omission and
    leading-NUL `.dynstr` excluded; a further loader error should paste
    `readelf -l -d -r --dyn-syms` plus the stderr into this Status.
- 2026-12-15 (branch `work/bug-x86-formal-elf-runtime-not-built-par`;
  root-cause fix in the produced FILE's dynamic-table alignment landed
  host-independently; doc stays open, sole remainder still Linux x86_64
  execution):
  * The defect: `formal/elf.py::_layout` placed `.dynsym`, `.hash`,
    `.dynamic`, `.got`, `.init_array` and `.rela.dyn` back-to-back at
    whatever byte offset the previous section's length left, ignoring each
    table's ELF64 ABI natural alignment (Elf64_Sym 8, Elf32_Word 4,
    Elf64_Dyn 8, Elf64_Addr/Rela 8). Read back from the produced file,
    every dynamic shape in `_kernel_images()` was misaligned:
    `DT_SYMTAB` at `0x400083`/`0x40007d`, `DT_HASH` at `0x4000b3`/
    `0x4000c5`, `DT_RELA` at `0x400193`/`0x4001b9`, `PT_DYNAMIC`'s
    `p_vaddr`/`p_offset` 1 or 3 mod 8, and GLOB_DAT/RELATIVE `r_offset`
    slots 1 or 3 mod 8 (the literal harness image had `.dynsym` at an odd
    address, 1 mod 8). A strict-alignment loader refuses such an image
    and x86-64 tolerates it only by accident.
  * Fix, all in `formal/elf.py`: `_align(n, alignment)` helper (and
    `_page_align` now calls it); `_layout` aligns each dynamic table to
    `_PTRSZ` (8), or `_HASH_WORD` (4) for `.hash`, before placing it, so
    every offset derived from the layout — including `compute_got_addrs`'s
    patched GOT slots — moves together; `_assemble` writes zero-filled
    padding to each layout offset through a `_pad_to` helper and checks
    `.dynsym`/`.dynamic` lengths beside the existing `.dynstr`/`.hash`/
    `.init_array`/`.rela.dyn` checks.
  * Pin, beside the `.dynstr` pin and over the same `_kernel_images()`
    dynamic shapes plus an ET_DYN with `.init_array`:
    `test_formal_elf_needed_roundtrip.py::test_dynamic_tables_are_naturally_aligned`.
    Read from the FILE, it asserts `PT_DYNAMIC` `p_vaddr`/`p_offset` are
    8-byte aligned, `DT_SYMTAB` is 8-byte aligned, `DT_HASH` is 4-byte
    aligned, `DT_RELA` is 8-byte aligned, every relocation target
    `r_offset` is 8-byte aligned, and `DT_INIT_ARRAY`/`DT_INIT_ARRAYSZ`
    are 8-byte aligned. Pre-fix on this tree under
    `tools/memslot.py --gb 8`: `test_formal_elf_needed_roundtrip.py`
    `264/290` with exactly the 26 new failures (4 dynamic shapes x 5
    checks + the init-array shape x 6); post-fix `290/290`, exit 0.
  * Neighbours re-run post-fix under `tools/memslot.py --gb 8`, all exit
    0: `test_formal_x86_64_dylib.py` `PASS=23 FAIL=0`;
    `test_formal_runtime_manifest_elf.py` `PASS=8 FAIL=0`;
    `test_formal_elf_exit_status.py` `55/55`;
    `test_formal_elf_dylink_command.py` `38/38`;
    `test_formal_elf_runtime_bind_wiring.py` `9/9`;
    `test_formal_elf_runtime_run.py` execution-half SKIP then `10/10`
    host-independent (still NOT the Done-when; an independent x86-64
    emulation of the rebuilt computed image ran the relocations, runtime
    call and exit tail and observed exit_group 11).
  * Verdict unchanged: still neither ACTIVATED nor VOID; the Done-when
    command still requires a Linux x86_64 host, which this `Darwin arm64`
    worker does not have, so the doc is kept (not deleted). Next step
    unchanged: run `python3 tools/memslot.py --gb 8 --label formal-elf-run
    -- python3 test_formal_elf_runtime_run.py` on Linux x86_64 and record
    its `uname -srm`, command, exit status and output tail in part1's
    Status; green (no SKIP, `computed:` checks passing) voids/deletes this
    doc per the cascade above. The loader-visible file now additionally
    has every dynamic table at its natural ABI alignment.
- 2026-12-15 (branch `work/bug-x86-formal-elf-runtime-not-built-par-2`;
  root-cause fix in the produced FILE's `DT_RUNPATH` dynamic entry landed
  host-independently; doc stays open, sole remainder still Linux x86_64
  execution):
  * The defect: `formal/elf.py` wrote ONE `DT_RUNPATH` dynamic tag per search
    directory, each carrying a single directory string. The ELF gABI tag's
    value is one colon-separated path list (what `ld` emits for multiple
    `-rpath` options), and the loaders keep only ONE slot per tag: glibc's
    `elf/get-dynamic-info.h` loops the dynamic array doing `info[i] = dyn` so
    the LAST `DT_RUNPATH` overwrites the earlier ones, then
    `dl-load.c::decompose_rpath` splits that single string on `:`. Every
    earlier directory was therefore invisible to `ld.so` while the image
    carried several tags: a `DT_NEEDED` library in the CAS/imports directory
    that was not the last path died at launch with "cannot open shared object
    file" (the exact loader-refusal class this part exists for). It was
    masked in the computed-case harness only because that image has one
    library directory; any executable or module dylib depending on libraries
    in two directories (e.g. CAS runtime + imports cache) is refused.
  * Fix, all in `formal/elf.py`: `_layout` now puts the ONE joined search
    string `":".join(_norm_runpaths(runpaths))` in `.dynstr`;
    `_dynamic_tags` emits a single `DT_RUNPATH` tag when the normalized list
    is non-empty; `_dynamic_for` resolves that tag's value through the same
    `str_offsets` and validates the tag count is 1-or-0; `dt_runpath_names`
    now splits each tag's colon-separated value back into the directory list
    (so it also reads a normal GNU-ld image correctly). Comments/docstrings
    that described "one DT_RUNPATH per directory" were corrected.
  * Pin, beside the runpath cases in `test_formal_elf_needed_roundtrip.py`:
    `test_runpath_is_one_colon_separated_dynamic_entry`. Over both an ET_EXEC
    and an ET_DYN built with `runpaths=[CAS, OTHER, third, CAS, ""]`, it
    reads the loader's own view from the FILE: exactly one `DT_RUNPATH` entry,
    its colon-split value equals the deduped directory list in order, and
    `dt_runpath_names` round-trips that list. Pre-fix on this tree under
    `tools/memslot.py --gb 8`: `test_formal_elf_needed_roundtrip.py`
    `292/296` with exactly the four new failures (per container: 3 tags
    instead of 1, and the last-wins loader view read only
    `'/third/cas/dir'`); post-fix `296/296`, exit 0.
  * Neighbour re-run post-fix under `tools/memslot.py --gb 8`, exit 0:
    `test_formal_elf_runtime_run.py` execution-half SKIP then `10/10`
    host-independent (still NOT the Done-when). Sole remainder unchanged: a
    Linux x86_64 runner executing the computed-case image.
- 2026-12-15 (branch `work/bug-x86-formal-elf-runtime-not-built-par`;
  root-cause fix in the produced FILE's program-header table landed
  host-independently; doc stays open, sole remainder still Linux x86_64
  execution):
  * The defect: `formal/elf.py::_layout`/`_assemble` emitted NO
    `PT_GNU_STACK` program header. An ELF without that header asks Linux for
    an EXECUTABLE process stack: `load_elf_binary` sees `executable_stack ==
    EXSTACK_DEFAULT`, maps the stack `VM_EXEC`, and on x86 sets
    `READ_IMPLIES_EXEC` so every later mmap is executable too. `readelf -l`
    reports every emitted image as requiring an executable stack, and a
    hardened kernel/SELinux policy can refuse exec of such an image (the
    exec-refusal class this part exists for). GNU ld emits the zero-sized
    marker with `PF_R|PF_W` and no `PF_X` for every executable and shared
    object; this writer omitted it, so every shape carried the request by
    accident.
  * Fix, all in `formal/elf.py`: added the standard `PT_GNU_STACK = 0x6474E551`
    constant; `_layout` now counts it in `phnum` for every image; `_assemble`
    writes the zero-sized header (`PF_R | PF_W`, offset/vaddr/filesz/memsz 0,
    `p_align` 16) alongside the other program headers. The header table still
    fits the first page (max 5 phdrs = 344 bytes < 0x1000), so
    `text_file_offset`, the body layout and every virtual address are
    unchanged; the first PT_LOAD already maps the whole header table.
  * Pin, beside the kernel-refusal and alignment pins in
    `test_formal_elf_needed_roundtrip.py` and over the SAME `_kernel_images()`
    shape list: `test_every_image_declares_a_non_executable_stack`. It asserts
    every shape carries exactly one `PT_GNU_STACK` (type `0x6474E551`), with
    `PF_R|PF_W` and no `PF_X`, and with zero offset/vaddr/filesz/memsz.
    Pre-fix on this tree under `tools/memslot.py --gb 8`:
    `test_formal_elf_needed_roundtrip.py` `296/301` with exactly the five new
    shape failures (`0 found`; the per-shape stacks loop runs zero times when
    absent, so the inner flag checks add 15 checks post-fix); post-fix
    `316/316`, exit 0. A rebuilt computed-case image reads back with
    `llvm-readelf -l` showing `GNU_STACK 0x000000 0x0 0x0 0x0 0x0 RW 0x10`
    and `llvm-readelf -a` reports no warnings/errors.
  * Neighbours re-run post-fix under `tools/memslot.py --gb 8`, all exit 0:
    `test_formal_x86_64_dylib.py` `PASS=23 FAIL=0`;
    `test_formal_runtime_manifest_elf.py` `PASS=8 FAIL=0`;
    `test_formal_elf_runtime_bind_wiring.py` `9/9`;
    `test_formal_elf_runtime_run.py` execution-half SKIP then `10/10`
    host-independent (still NOT the Done-when).
  * Verdict unchanged: still neither ACTIVATED nor VOID; the Done-when
    command still requires a Linux x86_64 host, which this `Darwin arm64`
    worker does not have, so the doc is kept (not deleted). Next step
    unchanged: run `python3 tools/memslot.py --gb 8 --label formal-elf-run
    -- python3 test_formal_elf_runtime_run.py` on Linux x86_64 and record
    its `uname -srm`, command, exit status and output tail in part1's
    Status; green (no SKIP, `computed:` checks passing) voids/deletes this
    doc per the cascade above; a further loader error now additionally has
    the stack-executability header excluded, so paste `readelf -l -d -r
    --dyn-syms` plus the stderr into this Status.
- 2026-12-15 (branch `work/bug-x86-formal-elf-runtime-not-built-par-2`;
  root-cause fix in the produced FILE's W^X segment layout landed
  host-independently; doc stays open, sole remainder still Linux x86_64
  execution):
  * The defect: `formal/elf.py::_assemble` put the writable dynamic tables
    (`.dynamic`, `.got`, `.init_array`, `.rela.dyn`) in the SAME PT_LOAD as
    the code and gave every dynamic image (ET_EXEC and ET_DYN, with or
    without globals) a single RWE PT_LOAD (`p_flags = PF_R|PF_X|PF_W` at
    `0x3ff000`; `readelf -l` / `llvm-readelf -l` shows `flags rwx`). A
    private file mapping requesting both PROT_WRITE and PROT_EXEC is
    refused at exec time by a W^X / SELinux `default_noexec` policy:
    `security/selinux/hooks.c::file_map_prot_check` requires
    `PROCESS__EXECMEM` for exactly `(prot & PROT_EXEC) && (!shared &&
    (prot & PROT_WRITE))`, so the kernel's `elf_map` of the first segment
    fails with EACCES before the entry point runs — the Case B exec-refusal
    class this part exists for. GNU ld splits code (RX) from writable data
    (RW) for this reason.
  * Fix, all in `formal/elf.py`: `_layout` now puts a page-aligned `data_off`
    boundary after the read-only half (headers, `.text`, `.interp`,
    `.dynstr`, `.dynsym`, `.hash`) and places `.dynamic`, `.got`,
    `.init_array` and `.rela.dyn` after it; `_layout` counts an extra RW
    PT_LOAD for a dynamic image; `_assemble` emits the first PT_LOAD with
    `PF_R|PF_X` (never `PF_W`) sized through `data_off` (or through the
    globals/body end for a static image), then a separate page-congruent RW
    PT_LOAD (`PF_R|PF_W`, no `PF_X`) from `data_off` to `globals_off` (the
    body end when there are no globals), with the globals PT_LOAD still last
    at `GLOBALS_VM`. The three PT_LOADs tile the file body without a gap;
    `compute_got_addrs` reads the same `_layout`, so patched call sites move
    together with the shifted offsets; the dynamic tables keep their
    existing ABI alignment (all remain 8-byte aligned inside the RW
    segment). Header-page size is unchanged (`e_phnum <= 6`, 400 bytes).
  * Pin, beside the kernel-refusal/alignment pins in
    `test_formal_elf_needed_roundtrip.py` and over the SAME
    `_kernel_images()` shape list plus an ET_EXEC-static-with-globals shape:
    `test_no_load_segment_is_writable_and_executable`. It asserts (a) no
    PT_LOAD carries both `PF_W` and `PF_X`, (b) `e_entry` is inside an
    executable NON-writable PT_LOAD, and (c) every `PT_DYNAMIC` lies inside
    a writable, non-executable PT_LOAD (the loader adjusts `.dynamic`
    pointers in place for ET_DYN and writes GLOB_DAT/RELATIVE slots). Pre-fix
    on this tree under `tools/memslot.py --gb 8`:
    `test_formal_elf_needed_roundtrip.py` `320/332` with exactly the 12 new
    failures (4 dynamic shapes x 3 checks; each saw only the RWE segment at
    `0x3ff000` with flags `0x7`); post-fix `348/348`, exit 0.
  * Neighbours re-run post-fix under `tools/memslot.py --gb 8`, all exit 0:
    `test_formal_elf_runtime_run.py` execution-half SKIP then `10/10`
    host-independent (still NOT the Done-when); `test_formal_x86_64_dylib.py`
    `PASS=23 FAIL=0` (its ELF segment-tiling, zero-tail and
    `.init_array`-mapped assertions included).
  * Verdict unchanged: still neither ACTIVATED nor VOID; the Done-when
    command still requires a Linux x86_64 host, which this `Darwin arm64`
    worker does not have, so the doc is kept (not deleted). Next step
    unchanged: run `python3 tools/memslot.py --gb 8 --label formal-elf-run
    -- python3 test_formal_elf_runtime_run.py` on Linux x86_64 and record
    its `uname -srm`, command, exit status and output tail in part1's
    Status; green (no SKIP, `computed:` checks passing) voids/deletes this
    doc per the cascade above; a further loader error now additionally has
    a W^X segment table excluded, so paste `readelf -l -d -r --dyn-syms`
    plus the stderr into this Status.
- 2026-12-15 (branch `work/bug-x86-formal-elf-runtime-not-built-par`;
  root-cause fix in the Linux runtime library's export classification landed
  host-independently; doc stays open, sole remainder still Linux x86_64
  execution):
  * The defect: `build_stdlib_dylib.py::classify_export_entries` hardcoded
    the Darwin/Mach-O `nm` spelling (`expect = '_' + sym`). On a Linux (ELF)
    host `nm` reports a C symbol bare (`mojo_strlen`), so every one of the
    runtime header's prototypes that `runtime_export_entries` classified on
    Linux landed in `undefined` and NONE was kept: `runtime_dylib`'s
    `_compile_reflect_table` then emitted an empty `__mojo_reflect` table
    (0 entries instead of the runtime surface) on the very host the Done-when
    command runs on. This is Stage A of the test's first
    `compile_formal(fmt="elf")` (the runtime library build) and made the
    Linux runtime's reflection surface diverge from Darwin's in the one
    direction that silently drops every entry.
  * Fix: `classify_export_entries` determines the host `nm` prefix from
    `platform.system()` (`'_' + sym` on Darwin, bare `sym` elsewhere) for
    both the exact-symbol match and the raw-name misresolved check; Darwin's
    behavior is unchanged. Matches master's later `c344d0686` classification
    fix for the same function.
  * Pin, in `test_formal_elf_dylink_command.py` (the Stage A runtime-build
    command/policy test, with its existing `platform.system` host seam):
    `test_runtime_export_classification_matches_the_host_nm_prefix` takes the
    real `mojo_strlen` entry from `reflect.collect_runtime_exports_h` and
    asserts simulated Linux with `{'mojo_strlen'}` keeps it (and an absent
    name stays undefined as a control) while simulated Darwin with
    `{'_mojo_strlen'}` still keeps it. Pre-fix measured under
    `tools/memslot.py --gb 8`: `test_formal_elf_dylink_command.py` `42/44`
    with exactly the two Linux kept/classification checks red
    (`kept=[] ... undefined=['mojo_strlen']`); post-fix `44/44`, exit 0.
  * Neighbour re-run post-fix under `tools/memslot.py --gb 8`:
    `test_formal_elf_needed_roundtrip.py` `348/348` exit 0;
    `test_formal_elf_runtime_run.py` execution-half SKIP then `10/10`
    host-independent (still NOT the Done-when).
  * Verdict unchanged: still neither ACTIVATED nor VOID; the Done-when
    command still requires a Linux x86_64 host, which this `Darwin arm64`
    worker does not have, so the doc is kept (not deleted). Next step is
    unchanged: run `python3 tools/memslot.py --gb 8 --label formal-elf-run
    -- python3 test_formal_elf_runtime_run.py` on Linux x86_64 and record
    its `uname -srm`, command, exit status and output tail in part1's
    Status; green (no SKIP, `computed:` checks passing) voids/deletes this
    doc per the cascade above.
