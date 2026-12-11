# GATE run-budget part19: convert 7 files from wall-clock run budgets to `run_captured`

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

- `test_gpu_offload_validation_nvidia_part7.py` — 1 wall run site(s)
- `test_import_integration.py` — 1 wall run site(s)
- `test_imported_callable_default_regression.py` — 1 wall run site(s)
- `test_mixed_cpp_link.py` — 1 wall run site(s)
- `test_module_boundary_regression.py` — 1 wall run site(s)
- `test_mutable_async_capture.py` — 1 wall run site(s)
- `test_nested_async_generic.py` — 1 wall run site(s)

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

- `python3 exec_budget.py --check test_gpu_offload_validation_nvidia_part7.py test_import_integration.py test_imported_callable_default_regression.py test_mixed_cpp_link.py test_module_boundary_regression.py test_mutable_async_capture.py test_nested_async_generic.py` exits 0.
- Each converted file's own quick test runs under
  `python3 tools/memslot.py --gb 8 --label <file> -- python3 <file>`, and its
  verdict matches HEAD's (same PASS/FAIL names). Record both runs in the
  commit message. Do not run `make check` or `make gate`.

## Done when

`python3 exec_budget.py --check test_gpu_offload_validation_nvidia_part7.py test_import_integration.py test_imported_callable_default_regression.py test_mixed_cpp_link.py test_module_boundary_regression.py test_mutable_async_capture.py test_nested_async_generic.py` exits 0. (Command and files are named
here so the part is checkable without reading the rest of the campaign.)

## Excluded from this part

Files owned by a claimed lane are not in any batch here; they are listed in
`GATE_run_wall_budget_still_load_reachable-part23`. If a file in this batch becomes
claimed before you start, drop it from the batch and say so in the commit.

## Status (2026-12-11)

PARTIAL. Landed: all seven files' run sites now go through
`exec_budget.run_captured` (default `RUN_CPU_BUDGET_S`; no per-file `cpu_s`
needed — see the measurements below), and each gained a
`test_every_run_is_cpu_bounded` AST pin (`exec_budget.wall_timeout_lines`) that
fails on HEAD and passes after. Compile/link budgets are untouched
(`BUILD_TIMEOUT`, `COMPILE_TIMEOUT_S`, `LINK_TIMEOUT_S`); the local
`RUN_TIMEOUT`/`RUN_TIMEOUT_S` constants were dropped (no importer uses them).

Still open: the `Done when` command, `python3 exec_budget.py --check <7 files>`,
does not exist in this tree. `exec_budget.py` only has `--census`; the `--check`
mode is `GATE_run_wall_budget_still_load_reachable-part1`, claimed by another
worker. Its definition was applied inline in this round instead (the same
`wall_timeout_sites` walk narrowed to `RUN_BUDGET_NAMES`): 7 run-budget sites
found on HEAD, 0 after — one per file, at
part7:64, import_integration:241, imported_callable_default:24,
mixed_cpp_link:130, module_boundary:191, mutable_async_capture:118,
nested_async_generic:119. Once part1 lands, run the command and delete this doc
in the same commit.

Measured healthy worst-case child RUN CPU, one run of each file (each under
`tools/memslot.py --gb 8`): 0.004 / 0.003 / 0.012 / 0.004 / 0.017 / 0.014 s for
import_integration, imported_callable_default, mixed_cpp_link,
module_boundary, mutable_async_capture, nested_async_generic — all below the
0.1 s threshold, so the default budget stands. part7's probe exceeds the
threshold only because it BLOCKS: ASan's symbolizer hangs in `atos -i -p` on
this host (`bugs/GATE_asan_atos_symbolizer_hangs.md`), which is why that file
keeps its own 120 s wall BACKSTOP rather than the 1500 s default — the row is
red on HEAD for that host reason and its cost must not grow 12x.

HEAD-unchanged rows: `test_module_boundary_regression.py` was 6/7 on HEAD and
is 7/8 after (the added pin passes; `imported_generator_mixed_str_int_call_sites_refused`
is the same pre-existing FAIL on both). `test_gpu_offload_validation_nvidia_part7.py`
is red on both HEAD and after — same 120 s wall, different exception class.
