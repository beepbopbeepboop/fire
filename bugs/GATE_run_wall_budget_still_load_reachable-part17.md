# GATE run-budget part17: convert 7 files from wall-clock run budgets to `run_captured`

Part of `GATE_run_wall_budget_still_load_reachable` (hard, replanned 2026-12-11). Depends on `GATE_run_wall_budget_still_load_reachable-part1`
(the `--check` mode). Converts the run sites of this batch and nothing else.

## Goal

Every child-process run in these files goes through
`exec_budget.run_captured(...)` (or `run_program`), so a run is bounded by its
own CPU time, not by a wall clock the machine's load can reach. Compiles and
links keep their wall budget (`BUILD_TIMEOUT`, `COMPILE_TIMEOUT_S`,
`LINK_TIMEOUT_S`): a compile is a wall budget on purpose. `7`
run-budget sites in total.

## Files

- `test_formal_metamorph.py` — 1 wall run site(s)
- `test_formal_mlir_precedence.py` — 1 wall run site(s)
- `test_formal_peephole.py` — 1 wall run site(s)
- `test_formal_platform.py` — 1 wall run site(s)
- `test_formal_posixpath.py` — 1 wall run site(s)
- `test_formal_random.py` — 1 wall run site(s)
- `test_formal_reproducible.py` — 1 wall run site(s)

## Method

For each file: replace every `subprocess.run(..., timeout=RUN_TIMEOUT_S)` /
`RUN_TIMEOUT` (and the `communicate`/`Popen` equivalents) with
`exec_budget.run_captured(...)`, keeping the return shape a
`CompletedProcess` so no assertion changes. Drop a local `RUN_TIMEOUT` only if
no importer uses it (grep first). Leave compile budgets alone.

The CPU budget stays the default `RUN_CPU_BUDGET_S` (10 s) unless the file's
measured healthy worst-case run is above 0.1 s CPU. Then size `cpu_s` at about
100x that worst case, record the measurement in the file's header comment, and
do not raise the global constant.

Do not "fix" a red row you find along the way by changing the bound. If a
converted file was red on HEAD, leave the verdict as it was and record it in
the commit message.

## Acceptance

- `python3 exec_budget.py --check test_formal_metamorph.py test_formal_mlir_precedence.py test_formal_peephole.py test_formal_platform.py test_formal_posixpath.py test_formal_random.py test_formal_reproducible.py` exits 0.
- Each converted file's own quick test runs under
  `python3 tools/memslot.py --gb 8 --label <file> -- python3 <file>`, and its
  verdict matches HEAD's (same PASS/FAIL names). Record both runs in the
  commit message. Do not run `make check` or `make gate`.

## Done when

`python3 exec_budget.py --check test_formal_metamorph.py test_formal_mlir_precedence.py test_formal_peephole.py test_formal_platform.py test_formal_posixpath.py test_formal_random.py test_formal_reproducible.py` exits 0. (Command and files are named
here so the part is checkable without reading the rest of the campaign.)

## Excluded from this part

Files owned by a claimed lane are not in any batch here; they are listed in
`GATE_run_wall_budget_still_load_reachable-part23`. If a file in this batch becomes
claimed before you start, drop it from the batch and say so in the commit.

## Status (2026-12-11)

**Landed (partial):** all 7 run sites converted to `exec_budget.run_captured`
(`test_formal_metamorph.py`, `test_formal_mlir_precedence.py`,
`test_formal_peephole.py`, `test_formal_platform.py`,
`test_formal_posixpath.py`, `test_formal_random.py`,
`test_formal_reproducible.py`). Compile/link budgets untouched. No run-budget
wall site remains in the seven files (shared walker `wall_timeout_sites` with
`RUN_BUDGET_NAMES`: 0 sites; HEAD had 7).

- Regression case `budget_converted_formal_files_have_no_wall_run_site` in
  `test_runner.py`: FAILS on HEAD's versions of the seven files (7 files
  listed), PASSES on the tree. `python3 test_runner.py`: 23 passed, 0 failed.
- Per-file verdicts match HEAD: metamorph 63/63 OK; mlir_precedence 40/0;
  peephole 1 failure (`test_both_ways_agree_on_every_example`, same as HEAD);
  platform 11/11; posixpath 5/0; random 7 pass / 2 fail (same two names as
  HEAD); reproducible 8/0.
- CPU sizing: measured every run per file. Only `test_formal_metamorph.py`
  exceeds 0.1 s CPU (0.159 s, its `--list-transforms` probe); it is sized to
  `cpu_s=16` with the measurement in the file's header comment. All others
  measured ≤ 0.084 s and keep the default `RUN_CPU_BUDGET_S`.

**Not done:** the doc's Done-when check, `python3 exec_budget.py --check <the
seven files>`, does not exist yet: `--check` is `GATE_run_wall_budget_still_load_reachable-part1`,
which is claimed by another lane and is not on this branch. Until part1 lands,
this doc stays (the named check fails with `unrecognized arguments`). Once
part1 is in, run that command; if it exits 0 the doc is fully done and is
deleted in the same commit with `python3 tools/dangling_doc_refs.py --ratchet`.
