# GATE run-budget part1: one check for "no wall run site left" in named files

Part of `GATE_run_wall_budget_still_load_reachable` (hard, replanned 2026-12-11). Parts 2..N convert the files
that still bound a child process by a wall clock, and they all need the same
verdict in the same form, so this part makes that verdict one command.

## Goal

Add `--check FILE [FILE ...]` to `exec_budget.py`. It runs the existing shared
AST walk (`wall_timeout_sites`, with the run-budget names `RUN_BUDGET_NAMES`)
over the named files and exits non-zero, printing `path:line: call(timeout=...)`
for every run-budget wall site it finds. With no sites it exits 0. This is the
same definition `--census --run-budget` already uses; `--check` only narrows it
to a list of files, so a converted file can be pinned without the whole tree.

No file's behaviour changes in this part. The census keeps its meaning.

## Acceptance

- `python3 exec_budget.py --check test_runner.py` (a file already converted)
  exits 0; `python3 exec_budget.py --check test_gimple.py` (not converted)
  exits 1 and names its run-budget sites.
- A missing path is an error (non-zero, the path named), not a silent pass.
- `--census` output is unchanged (`python3 exec_budget.py --census --run-budget`
  still prints the same 338 sites in 160 files as before this part).

## Done when

`test_runner.py` (exec_budget's own self-tests, `python3 test_runner.py`) gains
a case that builds a temporary fixture with a `subprocess.run(...,
timeout=RUN_TIMEOUT_S)` site and one with `run_captured`, and asserts
`--check` fails on the first and passes on the second. The command
`python3 test_runner.py` must pass.

Run under `python3 tools/memslot.py --gb 8 --label runner -- python3 test_runner.py`.

## Notes

Parts 2..N name this command as their Done-when, so its output format is part
of the interface: keep the `path:line:` prefix stable.
