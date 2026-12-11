# GATE run-budget part11: convert 7 files from wall-clock run budgets to `run_captured`

Part of `GATE_run_wall_budget_still_load_reachable` (hard, replanned 2026-12-11). Depends on `GATE_run_wall_budget_still_load_reachable-part1`
(the `--check` mode). Converts the run sites of this batch and nothing else.

## Goal

Every child-process run in these files goes through
`exec_budget.run_captured(...)` (or `run_program`), so a run is bounded by its
own CPU time, not by a wall clock the machine's load can reach. Compiles and
links keep their wall budget (`BUILD_TIMEOUT`, `COMPILE_TIMEOUT_S`,
`LINK_TIMEOUT_S`): a compile is a wall budget on purpose. `13`
run-budget sites in total.

## Files

- `test_regress_codegen_generator_frame.py` — 2 wall run site(s)
- `test_regress_gpu_offload_validation_modular_part1.py` — 2 wall run site(s)
- `test_regress_gpu_offload_validation_modular_part8.py` — 2 wall run site(s)
- `test_regress_list_extend_owned_kinds.py` — 2 wall run site(s)
- `test_regress_list_slot_store_kind.py` — 2 wall run site(s)
- `test_regression_ctor_temp_field_read_loses_element_type.py` — 2 wall run site(s)
- `test_arm64_emission.py` — 1 wall run site(s)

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

- `python3 exec_budget.py --check test_regress_codegen_generator_frame.py test_regress_gpu_offload_validation_modular_part1.py test_regress_gpu_offload_validation_modular_part8.py test_regress_list_extend_owned_kinds.py test_regress_list_slot_store_kind.py test_regression_ctor_temp_field_read_loses_element_type.py test_arm64_emission.py` exits 0.
- Each converted file's own quick test runs under
  `python3 tools/memslot.py --gb 8 --label <file> -- python3 <file>`, and its
  verdict matches HEAD's (same PASS/FAIL names). Record both runs in the
  commit message. Do not run `make check` or `make gate`.

## Done when

`python3 exec_budget.py --check test_regress_codegen_generator_frame.py test_regress_gpu_offload_validation_modular_part1.py test_regress_gpu_offload_validation_modular_part8.py test_regress_list_extend_owned_kinds.py test_regress_list_slot_store_kind.py test_regression_ctor_temp_field_read_loses_element_type.py test_arm64_emission.py` exits 0. (Command and files are named
here so the part is checkable without reading the rest of the campaign.)

## Excluded from this part

Files owned by a claimed lane are not in any batch here; they are listed in
`GATE_run_wall_budget_still_load_reachable-part23`. If a file in this batch becomes
claimed before you start, drop it from the batch and say so in the commit.

## Status (2026-12-11)

**Landed (partial, the conversion itself):** all 13 run sites in the seven files
now go through `exec_budget.run_captured`; compile and build sites keep their wall
budgets. `test_regress_gpu_offload_validation_modular_part1.py` and `..._part8.py`
carry a sized `RUN_CPU_S` (20 s and 40 s) with the measured healthy worst-case run
recorded in the file header (0.179 s and 0.370 s CPU). The other five files keep the
default 10 s, since their measured worst run is under 0.1 s CPU. The two files that
caught `subprocess.TimeoutExpired` around a run now also catch `BudgetExceeded`.
A regression pin, `budget_run_cpu_bounded_batch_has_no_wall_run_site` in
`test_runner.py`, fails on HEAD (its walk finds 13 run sites) and passes after.

**Still open (the Done-when check):** the acceptance command
`python3 exec_budget.py --check <the seven files>` cannot run yet. `--check` is
the deliverable of part1 (`GATE_run_wall_budget_still_load_reachable-part1`), which
is claimed by another lane and is not on master. This doc is therefore not deleted.
Once part1 lands, run the command; exit 0 closes this part and the doc is deleted.

**Verdicts, unchanged from HEAD:** `test_arm64_emission.py` is red on HEAD (PASS=6
FAIL=5) and identically red after. `test_regression_ctor_temp_field_read_loses_element_type.py`
is red on HEAD (compiled output differs from CPython) and identically red after.
`test_regress_codegen_generator_frame.py` has no `__main__`; under pytest,
`test_regression_gen_nested_def_yield` and `test_regression_t3_async_non_scalar_return`
fail on HEAD and after, and the converted `..._matches_cpython` test passes.
