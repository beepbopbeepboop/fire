SPLIT: GATE_run_wall_budget_still_load_reachable-part23-part1, GATE_run_wall_budget_still_load_reachable-part23-part2, GATE_run_wall_budget_still_load_reachable-part23-part3, GATE_run_wall_budget_still_load_reachable-part23-part4, GATE_run_wall_budget_still_load_reachable-part23-part5, GATE_run_wall_budget_still_load_reachable-part23-part6, GATE_run_wall_budget_still_load_reachable-part23-part7, GATE_run_wall_budget_still_load_reachable-part23-part8, GATE_run_wall_budget_still_load_reachable-part23-part9, GATE_run_wall_budget_still_load_reachable-part23-part10

# GATE run-budget part23: the claimed-lane files and the tree-wide pin

Part of `GATE_run_wall_budget_still_load_reachable` (hard, replanned 2026-12-11). Depends on `GATE_run_wall_budget_still_load_reachable-part1`
and on every batch part above. **Blocked on other lanes:** each file below is
owned by a claimed lane (`python3 tools/control.py claims`). Do not convert a
file while its lane holds the claim; convert it when the lane lands.

## Held files (120 run-budget sites in 16 files)

- `test_gimple.py` — 61 site(s)
- `test_gimple_generator_runner.py` — 16 site(s)
- `test_gimple_runner.py` — 11 site(s)
- `test_formal_os.py` — 7 site(s)
- `test_formal_admitted.py` — 4 site(s)
- `test_formal_optional.py` — 3 site(s)
- `test_formal_time.py` — 3 site(s)
- `test_formal_value_model.py` — 3 site(s)
- `test_formal_receiver_position.py` — 2 site(s)
- `test_regress_codegen_contextlib_part5_p2_callable_local_call.py` — 2 site(s)
- `test_selfhost.py` — 2 site(s)
- `tools/pydiff.py` — 2 site(s)
- `test_codegen_contextlib_aexit_asyncgen.py` — 1 site(s)
- `test_formal_os_backing.py` — 1 site(s)
- `test_gimple_class_import_cross_module.py` — 1 site(s)
- `test_gimple_module_global_pending_owner.py` — 1 site(s)

## Goal

Make `python3 exec_budget.py --census --run-budget` report `0 wall ...
site(s)` and retire the per-file pins that now duplicate the shared walk:
`test_every_run_is_cpu_bounded` / `_run_children_are_cpu_bounded` /
`check_every_run_is_cpu_bounded` (one copy per converted file) should call
`exec_budget.wall_timeout_lines` through one helper rather than each keep its
own, per CLAUDE.md "consolidate duplicates".

## Acceptance

- `python3 exec_budget.py --census --run-budget` prints
  `0 wall `timeout=` site(s) in 0 file(s)`.
- `test_suite.py`'s `STALE_PER_CHILD_BUDGETS` ratchet is empty for the
  sites that spell their budget as a number.
- `--check` over every `test_*.py` and `tools/*.py` exits 0; it is registered
  as one job in `tools/suite.py`'s `check` bucket (this part is the one place a
  registration is part of the work).

## Done when

`python3 exec_budget.py --census --run-budget` prints `0 wall ...` and
`python3 test_suite.py` passes. Only then is `GATE_run_wall_budget_still_load_reachable.md` deleted (its own
Done-when).
