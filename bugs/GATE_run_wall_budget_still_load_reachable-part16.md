# GATE run-budget part16: convert 7 files from wall-clock run budgets to `run_captured`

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

- `test_formal_html.py` — 1 wall run site(s)
- `test_formal_int_semantics.py` — 1 wall run site(s)
- `test_formal_json.py` — 1 wall run site(s)
- `test_formal_link_accounting.py` — 1 wall run site(s)
- `test_formal_list_splat.py` — 1 wall run site(s)
- `test_formal_loop_invariants.py` — 1 wall run site(s)
- `test_formal_match.py` — 1 wall run site(s)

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

- `python3 exec_budget.py --check test_formal_html.py test_formal_int_semantics.py test_formal_json.py test_formal_link_accounting.py test_formal_list_splat.py test_formal_loop_invariants.py test_formal_match.py` exits 0.
- Each converted file's own quick test runs under
  `python3 tools/memslot.py --gb 8 --label <file> -- python3 <file>`, and its
  verdict matches HEAD's (same PASS/FAIL names). Record both runs in the
  commit message. Do not run `make check` or `make gate`.

## Done when

`python3 exec_budget.py --check test_formal_html.py test_formal_int_semantics.py test_formal_json.py test_formal_link_accounting.py test_formal_list_splat.py test_formal_loop_invariants.py test_formal_match.py` exits 0. (Command and files are named
here so the part is checkable without reading the rest of the campaign.)

## Excluded from this part

Files owned by a claimed lane are not in any batch here; they are listed in
`GATE_run_wall_budget_still_load_reachable-part23`. If a file in this batch becomes
claimed before you start, drop it from the batch and say so in the commit.

## Status (2026-12-11)

PARTIAL. The seven run sites are converted to `exec_budget.run_captured`, so
no run in these files is bounded by a wall clock any more. The doc stays open
because its Done-when command cannot run yet:

- `python3 exec_budget.py --check ...` does not exist. `--check` is part1's
  deliverable and part1 is claimed by another worker. Until it lands, the same
  verdict was checked with `exec_budget.wall_timeout_sites` over the seven
  files: 0 run-budget wall sites remain (compile budgets are exempt by name).
- Measured healthy CPU per run: html 0.02 s, int_semantics 0.014 s,
  link_accounting 0.007 s, list_splat 0.029 s, loop_invariants 0.015 s,
  match 0.011 s, all on the default 10 s budget. json's `dumps_cp3328` is
  11.44 s CPU and passes, so json sizes its run budget at `RUN_CPU_S = 1200`.

Verdicts, converted vs HEAD (same PASS/FAIL names in every file):
html 4/4, int_semantics, link_accounting, list_splat and loop_invariants
pass, json 9/10 and match 102/110 on both trees. The pre-existing failures
are not budget-related: json `loads` (integer wrap) and match's 8
refusal-text rows.

Next step: once part1 lands, run the Done-when command. If it exits 0 and the
verdicts above still hold, delete this doc in that commit.
