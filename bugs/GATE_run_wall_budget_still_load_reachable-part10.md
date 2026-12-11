# GATE run-budget part10: convert 7 files from wall-clock run budgets to `run_captured`

Part of `GATE_run_wall_budget_still_load_reachable` (hard, replanned 2026-12-11). Depends on `GATE_run_wall_budget_still_load_reachable-part1`
(the `--check` mode). Converts the run sites of this batch and nothing else.

## Goal

Every child-process run in these files goes through
`exec_budget.run_captured(...)` (or `run_program`), so a run is bounded by its
own CPU time, not by a wall clock the machine's load can reach. Compiles and
links keep their wall budget (`BUILD_TIMEOUT`, `COMPILE_TIMEOUT_S`,
`LINK_TIMEOUT_S`): a compile is a wall budget on purpose. `14`
run-budget sites in total.

## Files

- `test_mid_gate_kinds_bug.py` — 2 wall run site(s)
- `test_module_attr_module_call.py` — 2 wall run site(s)
- `test_namedtuple_formal.py` — 2 wall run site(s)
- `test_nested_generator_for_in_coroutine.py` — 2 wall run site(s)
- `test_nested_generator_yield_from_in_coroutine.py` — 2 wall run site(s)
- `test_nonascii_len_regression.py` — 2 wall run site(s)
- `test_nonlocal.py` — 2 wall run site(s)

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

- `python3 exec_budget.py --check test_mid_gate_kinds_bug.py test_module_attr_module_call.py test_namedtuple_formal.py test_nested_generator_for_in_coroutine.py test_nested_generator_yield_from_in_coroutine.py test_nonascii_len_regression.py test_nonlocal.py` exits 0.
- Each converted file's own quick test runs under
  `python3 tools/memslot.py --gb 8 --label <file> -- python3 <file>`, and its
  verdict matches HEAD's (same PASS/FAIL names). Record both runs in the
  commit message. Do not run `make check` or `make gate`.

## Done when

`python3 exec_budget.py --check test_mid_gate_kinds_bug.py test_module_attr_module_call.py test_namedtuple_formal.py test_nested_generator_for_in_coroutine.py test_nested_generator_yield_from_in_coroutine.py test_nonascii_len_regression.py test_nonlocal.py` exits 0. (Command and files are named
here so the part is checkable without reading the rest of the campaign.)

## Excluded from this part

Files owned by a claimed lane are not in any batch here; they are listed in
`GATE_run_wall_budget_still_load_reachable-part23`. If a file in this batch becomes
claimed before you start, drop it from the batch and say so in the commit.

## Status (2026-12-11)

Landed: all 14 run sites in the 7 files are on `exec_budget.run_captured`
(compiles keep their compile budgets). Each file has a `test_every_run_is_cpu_bounded`
pin (`exec_budget.wall_timeout_lines`), red on HEAD at the 14 lines and green
after. `test_nonlocal.py` and `test_nonascii_len_regression.py` run the
interpreter (`fire.py run`), measured 0.18-0.19 s CPU worst case, so they use
`cpu_s=20` (~100x); the global `RUN_CPU_BUDGET_S` is unchanged.

Not done: the Done-when command (`exec_budget.py --check ...`) does not exist
yet. That is part1's deliverable and part1 is claimed by another lane, so this
doc stays open until part1 lands; the pins above check the same property
per file in the meantime. Once `--check` exists, run the Done-when command and,
if it exits 0, delete this doc in that commit.

Pre-existing red on HEAD, left as is: `test_nested_generator_yield_from_in_coroutine.py`
`negative-rebound` (refusal text mismatch). Not caused by this conversion.
