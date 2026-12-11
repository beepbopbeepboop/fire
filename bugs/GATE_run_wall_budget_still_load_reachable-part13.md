# GATE run-budget part13: convert 7 files from wall-clock run budgets to `run_captured`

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

- `test_codegen_async_method_exc_args.py` — 1 wall run site(s)
- `test_codegen_async_method_self_call.py` — 1 wall run site(s)
- `test_codegen_async_variadic_closure_call.py` — 1 wall run site(s)
- `test_codegen_async_with_vararg_aexit.py` — 1 wall run site(s)
- `test_codegen_dyn_await_aclose.py` — 1 wall run site(s)
- `test_codegen_dyn_await_anext.py` — 1 wall run site(s)
- `test_codegen_dyn_await_athrow.py` — 1 wall run site(s)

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

- `python3 exec_budget.py --check test_codegen_async_method_exc_args.py test_codegen_async_method_self_call.py test_codegen_async_variadic_closure_call.py test_codegen_async_with_vararg_aexit.py test_codegen_dyn_await_aclose.py test_codegen_dyn_await_anext.py test_codegen_dyn_await_athrow.py` exits 0.
- Each converted file's own quick test runs under
  `python3 tools/memslot.py --gb 8 --label <file> -- python3 <file>`, and its
  verdict matches HEAD's (same PASS/FAIL names). Record both runs in the
  commit message. Do not run `make check` or `make gate`.

## Done when

`python3 exec_budget.py --check test_codegen_async_method_exc_args.py test_codegen_async_method_self_call.py test_codegen_async_variadic_closure_call.py test_codegen_async_with_vararg_aexit.py test_codegen_dyn_await_aclose.py test_codegen_dyn_await_anext.py test_codegen_dyn_await_athrow.py` exits 0. (Command and files are named
here so the part is checkable without reading the rest of the campaign.)

## Excluded from this part

Files owned by a claimed lane are not in any batch here; they are listed in
`GATE_run_wall_budget_still_load_reachable-part23`. If a file in this batch becomes
claimed before you start, drop it from the batch and say so in the commit.

## Status (2026-12-11)

PARTIAL. Landed: the seven files' run sites now go through
`exec_budget.run_captured` (default `RUN_CPU_BUDGET_S`), and each gained a
`test_every_run_is_cpu_bounded` pin that fails on HEAD (wall `timeout=` at
line 85 / 189 etc.) and passes after. Measured healthy worst-case run CPU is
about 0.02 s per compiled program across all seven files (below the 0.1 s
threshold, so no per-file `cpu_s`). Every file's verdict matches HEAD.

Still open: the `Done when` command, `python3 exec_budget.py --check <7 files>`,
does not exist in this tree. `exec_budget.py` only has `--census`. That `--check`
mode is `GATE_run_wall_budget_still_load_reachable-part1`, which another worker
claims. Once it lands, run the command and delete this doc in the same commit.
