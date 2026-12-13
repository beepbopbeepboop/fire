# GATE run-budget part23-part10: register the tree-wide run-budget pin in the `check` bucket and retire the empty census

Part of `GATE_run_wall_budget_still_load_reachable-part23` (hard, replanned 2026-12-11).
Depends on `part23-part2` through `part23-part9`: every run site must already be converted
before this part can make the pin pass. This is the one part that adds a `tools/suite.py` registration.
Also depends on the residue census (`STALE_PER_CHILD_BUDGETS` in `test_suite.py`) matching the
AST walk: the `budgets:` section was red on HEAD (census drift, reconciled 2026-12-11), so the
Done-when below cannot pass unless that reconciliation is still in place.

## Goal

Once the census reads `0 wall ...`, the run-budget pin is a registered job in the `check`
bucket, so a new wall-clock run site fails the everyday gate. Also remove the numeric
`STALE_PER_CHILD_BUDGETS` rows that are now converted.

## Acceptance

- `python3 exec_budget.py --census --run-budget` prints `0 wall `timeout=` site(s) in 0 file(s)`.
- `tools/suite.py` registers one job, `exec-budget-check`, that runs
  `python3 exec_budget.py --check` over every `test_*.py` and `tools/*.py`, and it is in the `check` bucket.
- `test_suite.py`'s `STALE_PER_CHILD_BUDGETS` has no row for a file that is now converted.

## Done when

`python3 test_suite.py` exits 0. (It contains the `budgets:` checks for the census, the
residue, and the STALE ratchet. Do not run `make check` or `make gate`.)

## Status

- **2026-12-12 (respin a20r-1) — the strict end state lands: census 0, pin
  registered in `check`, all `budgets:` checks pass. The doc stays open only
  because `python3 test_suite.py` still exits 1 on five pre-existing
  non-budgets failures.** This respins the unlanded
  `work/bug-gate-run-wall-budget-still-load-reac` series (registration,
  compile-site conversions, swarm conversion) on today's master, where its
  own remaining steps -- delete the residue table, `test_suite.py` green --
  can finally be taken: the walk here was 4 sites in 3 files, not its old
  base's 36.

  What landed:

  - The last 4 sites are gone, three different ways, by kind of child:
    `test_gpu_offload_validation_nvidia_ptx_endtoend.py`'s `_memslot` no
    longer threads a `timeout` parameter (both callers passed
    `BUILD_TIMEOUT`; both children are compiles, and the named compile
    budget is now spelled at the `subprocess.run` site -- value-identical);
    `tools/tu_grind.py`'s `classify` spells `COMPILE_TIMEOUT_S` at its three
    compile sites instead of a `timeout=180` parameter (its only caller used
    the default, which had no measurement behind it); `tools/swarm.py`'s
    `ctl`/`ctl_script` run through `exec_budget.run_captured` with
    `wall_s=timeout` and `cpu_s=timeout` (`CTL_TIMEOUT_S = 900`, unchanged):
    the wall bound stays the wedge detector it has been since 2026-11-20 (a
    step blocked on I/O never burns CPU), the CPU bound is sized to match so
    no legitimate step is cut earlier, a breach is logged with
    step/seconds/bound-kind and the pass goes on with the same synthesized
    `CompletedProcess(args, 1, "", "")`, and the child's whole process group
    is tree-killed on a breach. `python3 exec_budget.py --census
    --run-budget` now prints `0 wall `timeout=` site(s) in 0 file(s)` (4 in
    3 files before this commit).
  - `exec_budget.py --check-tree`: the pin's command, and `--check` over
    every `test_*.py` and `tools/*.py` spelled as one command -- it walks
    the SAME corpus as `--census` through one shared `census_paths()`
    (`check_files` and `check_tree` share `_collect_run_sites`), so the pin
    and the census cannot disagree about what a site or a file is, and the
    registered argv does not freeze a thousand-file list at import time.
    Strict from birth: there is no residue table, because the census is
    already 0, so any site fails (exit 1) and an unparsable file is exit 2,
    never a silent pass.
  - `tools/suite.py` registers `exec-budget-check`
    (`[PY, 'exec_budget.py', '--check-tree']`, `mem='tiny'`, measured
    0.1 GB) in the `check` bucket, uncached on purpose: the input is the
    whole tree's call sites, and a recorded PASS would replay over exactly
    the new site the pin exists to catch.
  - `test_exec_budget_stdin.py` gains `TestCheckTreePin` (a named run site
    and a param-threaded `[sys.executable, ...]` run fail; a named compile
    budget and a param-threaded gcc argv pass; an unparsable file is exit 2;
    this tree is at 0) and `TestSwarmCtlBound` (the pin on `tools/swarm.py`,
    `ctl`'s argv/cwd/bounds, and both logged-and-go-on breaches through a
    stubbed `run_captured`): 21/21 pass.
  - `STALE_PER_CHILD_BUDGETS`: no row dropped -- none of the three converted
    files had one (the walk covers test files, and neither tools file is in
    it). One row ADDED for the drift this tree's baseline walk found, the
    reconciliation this doc's Done-when depends on:
    `test_land_replan_bridge_decision_regress.py: 1`, a `git merge-tree`
    host-tool invocation at `timeout=300`, read at its call site.

  Verification (all under `tools/memslot.py --gb 8`, this worktree):
  `exec_budget.py --check-tree` rc 0 printing the 0-sites line;
  `tools/suite.py exec-budget-check` 1 passed at 0.1 GB peak;
  `test_exec_budget_stdin.py` 21/21; `test_gpu_offload_validation_nvidia_ptx_endtoend.py`
  4 OK (1 CUDA skip, the `_memslot` compile path exercised);
  `tools/test_swarm_log_quiet.py` 6/6; a real `swarm.ctl(['claims'])` smoke
  rc 0; `tools/tu_grind.py` imports clean. `python3 test_suite.py`: 581
  passed / 7 failed before this change, 584 / 5 after -- every `budgets:`
  check passes (walk: 215 adopted files, 0 stale literals; residue census
  exact; not allowed to grow), and the 5 remaining failures are the same
  pre-existing non-budgets ones on both sides: `disabled:` x2, `the estate`,
  `formal doc index`, and `doc status` (CRASH.md). Those are the subjects
  of `bugs/gate-suite-self-test.md`, under which `suite-self-test` itself is
  `disabled=`; no compiled-path file is touched here, so no stdlib compile
  is owed. `tools/dangling_doc_refs.py --ratchet` clean.

  Remaining, in order:
  1. `bugs/gate-suite-self-test.md` lands (the disabled-registry census, the
     estate, the formal doc index sort, and CRASH.md's stale status row),
     after which `python3 test_suite.py` exits 0.
  2. Delete this doc in that commit, drop `part23-part10` from the SPLIT
     line in `bugs/hard/GATE_run_wall_budget_still_load_reachable-part23.md`,
     and run `python3 tools/dangling_doc_refs.py --ratchet`.
