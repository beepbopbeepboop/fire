# GATE run-budget part14: convert 7 files from wall-clock run budgets to `run_captured`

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

- `test_codegen_import_extern_annotated_ptr_return.py` — 1 wall run site(s)
- `test_codegen_import_extern_unannotated_param_dropped_arity.py` — 1 wall run site(s)
- `test_comptime_bracket_params.py` — 1 wall run site(s)
- `test_container_constructor_arg_um.py` — 1 wall run site(s)
- `test_coro_detached_async.py` — 1 wall run site(s)
- `test_coro_future_await.py` — 1 wall run site(s)
- `test_coro_runtime.py` — 1 wall run site(s)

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

- `python3 exec_budget.py --check test_codegen_import_extern_annotated_ptr_return.py test_codegen_import_extern_unannotated_param_dropped_arity.py test_comptime_bracket_params.py test_container_constructor_arg_um.py test_coro_detached_async.py test_coro_future_await.py test_coro_runtime.py` exits 0.
- Each converted file's own quick test runs under
  `python3 tools/memslot.py --gb 8 --label <file> -- python3 <file>`, and its
  verdict matches HEAD's (same PASS/FAIL names). Record both runs in the
  commit message. Do not run `make check` or `make gate`.

## Done when

`python3 exec_budget.py --check test_codegen_import_extern_annotated_ptr_return.py test_codegen_import_extern_unannotated_param_dropped_arity.py test_comptime_bracket_params.py test_container_constructor_arg_um.py test_coro_detached_async.py test_coro_future_await.py test_coro_runtime.py` exits 0. (Command and files are named
here so the part is checkable without reading the rest of the campaign.)

## Excluded from this part

Files owned by a claimed lane are not in any batch here; they are listed in
`GATE_run_wall_budget_still_load_reachable-part23`. If a file in this batch becomes
claimed before you start, drop it from the batch and say so in the commit.

## Status (2026-12-11)

Landed: all 7 run sites converted to `exec_budget.run_captured`. Verified with
an AST walk using `exec_budget.wall_timeout_sites` + `RUN_BUDGET_NAMES` (the
definition `--check` will use): 0 run-budget wall sites remain in these files.
Every converted file's own quick test passes with the same PASS names/counts as
HEAD. `test_container_constructor_arg_um.py` carries `cpu_s=14` (measured
healthy run 0.13 s CPU, see its header); the rest use the default 10 s.

Remaining: the named Done-when command `python3 exec_budget.py --check ...`
cannot run yet because `--check` is part1's work (not on master). This doc is
NOT deleted until that command exits 0. Next step: once part1 lands, run the
Done-when command; if it exits 0, `git rm` this doc and run
`python3 tools/dangling_doc_refs.py --ratchet` in the same commit.
