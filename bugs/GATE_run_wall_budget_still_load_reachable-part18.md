# GATE run-budget part18: convert 7 files from wall-clock run budgets to `run_captured`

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

- `test_formal_shlex.py` — 1 wall run site(s)
- `test_formal_stat.py` — 1 wall run site(s)
- `test_formal_str_methods.py` — 1 wall run site(s)
- `test_formal_target_queries.py` — 1 wall run site(s)
- `test_formal_textwrap.py` — 1 wall run site(s)
- `test_formal_x86_64_parity.py` — 1 wall run site(s)
- `test_gpu_offload_validation_nvidia_part6.py` — 1 wall run site(s)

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

- `python3 exec_budget.py --check test_formal_shlex.py test_formal_stat.py test_formal_str_methods.py test_formal_target_queries.py test_formal_textwrap.py test_formal_x86_64_parity.py test_gpu_offload_validation_nvidia_part6.py` exits 0.
- Each converted file's own quick test runs under
  `python3 tools/memslot.py --gb 8 --label <file> -- python3 <file>`, and its
  verdict matches HEAD's (same PASS/FAIL names). Record both runs in the
  commit message. Do not run `make check` or `make gate`.

## Done when

`python3 exec_budget.py --check test_formal_shlex.py test_formal_stat.py test_formal_str_methods.py test_formal_target_queries.py test_formal_textwrap.py test_formal_x86_64_parity.py test_gpu_offload_validation_nvidia_part6.py` exits 0. (Command and files are named
here so the part is checkable without reading the rest of the campaign.)

## Status (2026-12-11)

Landed (partial, this doc stays open):

* All seven files' run sites are `run_captured` (CPU-bounded, default
  `RUN_CPU_BUDGET_S`). Compile budgets (`BUILD_TIMEOUT`) untouched. Each file
  gained a regression pin over the shared walk `exec_budget.wall_timeout_lines`
  (gpu file: `test_every_run_is_cpu_bounded`, run-budget-named sites, the
  census definition). On HEAD's versions each pin reports the `RUN_TIMEOUT`
  run site; on the converted files each reports none.
* `target_queries`' `TimeoutExpired` handlers also catch `BudgetExceeded`
  (`parity` likewise) so a wedge still lands in the "timed out" verdict.

Not done:

* **Done-when not met:** `exec_budget.py --check` (part1) is not on master or
  this branch; part1 is claimed by another worker. The acceptance command
  cannot run yet. Nothing was edited in `exec_budget.py`.
* **Gpu file (`test_gpu_offload_validation_nvidia_part6.py`) verdict changed.**
  HEAD: the ASan probe run hits its 120 s wall `TimeoutExpired` and the file is
  red. Converted: the probe is blocked (no CPU progress), so the CPU bound
  never fires and only the 1500 s wall backstop reaps it; the file was killed
  by memcap at its 20 min limit, peak 1.0 GB. Still red, but the failure now
  takes ~25 min. Decide: a shorter backstop for run-budget sites, or accept.
  Not changed here.
* Gpu file's line ~231 (`fire.py --sanitize` refusal, `input=''`) and the
  three `fire.py build` lines with literal `timeout=120` are not run-budget
  named; `run_captured` has no `input=` yet. Left for the stale-literal ratchet.

Quick-test verdicts (`python3 tools/memslot.py --gb 8 ... -- python3 -u`, via a
wrapper that records each run's CPU; logs in the worktree's `.tmp/`):

| file | converted | HEAD | max run CPU |
|---|---|---|---|
| `test_formal_shlex.py` | PASS=5 FAIL=0 | not run | 0.014 s |
| `test_formal_stat.py` | 4/4 groups | not run | 0.097 s (near the 0.1 s line; default kept) |
| `test_formal_str_methods.py` | 2150/2150 | not run | 0.015 s |
| `test_formal_target_queries.py` | PASS=28 FAIL=4 | PASS=28 FAIL=4 (same four names) | 0.004 s |
| `test_formal_textwrap.py` | PASS=7 FAIL=0 | not run | 0.014 s |
| `test_formal_x86_64_parity.py` | PASS=91 FAIL=0 | not run | 0.040 s |
| gpu part6 | timed out at 20 min | red at 120 s wall | not measured |

The `target_queries` four are pre-existing (bool printed as `True` against
`1`), not from this conversion.

## Excluded from this part

Files owned by a claimed lane are not in any batch here; they are listed in
`GATE_run_wall_budget_still_load_reachable-part23`. If a file in this batch becomes
claimed before you start, drop it from the batch and say so in the commit.
