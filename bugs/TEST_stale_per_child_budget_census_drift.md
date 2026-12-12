# TEST: STALE_PER_CHILD_BUDGETS census has drifted from the AST walk (red on HEAD)

Found 2026-12-11 by replanning `GATE_run_wall_budget_still_load_reachable-part23`.

## What I ran and saw

    python3 test_budget_regression_pin.py

prints, among others:

    FAIL  budgets: no adopted file still spells a per-child timeout as a literal: 4 site(s): test_gpu_offload_validation_nvidia_part6.py:179 timeout=120, ... (4 sites)
    FAIL  budgets: the residue census is the residue: ... census-only: test_formal_dylib.py
    FAIL  budgets: the residue is not allowed to GROW: 102 files carry a literal against a census of 67
          budgets: 189 literal(s) in 102 unconverted file(s), 17 in 4 where the budget is the subject

so `test_suite.py`'s `test_no_stale_per_child_budget_is_left_as_a_literal` is red on HEAD.
About 35 files have literal `timeout=` rows the census does not list (e.g.
`test_gir_selfhost_worklist_part9.py: walk 1`, `test_gpu_offload_validation_nvidia_part6.py: walk 4`),
and `test_formal_dylib.py` is in the census with a count the walk no longer matches.

## Expected

The census `STALE_PER_CHILD_BUDGETS` matches the walk exactly, as its own comment says,
so the ratchet reports only real changes.

## Exact next step

1. Decide per file whether the literal is a real child budget (a residue row) or a
   converted site that should be `run_captured` (a run site, fix the call).
   `python3 exec_budget.py --census` shows the run/compile split.
2. Regenerate the table from the walk in one commit, with the reason for each row
   that is added (the file's `timeout=` call and what it bounds).
3. Only then does `test_suite.py`'s `budgets:` section pass. The run-budget
   campaign (`GATE_run_wall_budget_still_load_reachable-part23`) and its last
   part depend on this being green.
