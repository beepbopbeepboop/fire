# GATE: a run bounded by wall clock is still reachable by gate load

**Filed 2026-12-09 by worker `bug-gate-runner-2`, after fixing the `runner`
instance.** This is the residual class, not the `runner` bug (whose doc was
deleted by its fix: `31656bd54`, `86da920f4`).

## What I ran and saw

The full gate at `8676ef1bd6` reported `runner`'s `test_simple_mojo` as
`timed out after 120 seconds`; that program runs in 0.15 s and the job passed
17/17 alone in 102 s. The budget that fired was `exec_budget.RUN_TIMEOUT_S`
(120 s), a wall clock. The same gate ran `runner` for 726 s against 102 s
healthy, and `pydiff-ratchet` 1373 s / `runtimediff` 21:48, so the whole timing
table moves with the box's load (96/96 GB reserved, 18 whole-closure compiles
at once). A wall budget is a claim about the machine as well as the program,
and no constant chosen from healthy-machine numbers is a bound on how bad the
load can get.

`runner` no longer has this problem: `exec_budget.run_program` bounds a child
by `RLIMIT_CPU` (a starved child cannot reach it, a spinning one does) and
keeps the wall clock only as a backstop for a child that consumes no CPU at
all. See `exec_budget.py`'s section "the RUN bound that load cannot reach".

**Still on a wall clock:** 183 files reference `RUN_TIMEOUT_S`/`RUN_TIMEOUT`
(611 call sites), 124 of them through `exec_budget`. Any of them can be the
next `runner`: same symptom (a `timed out after N seconds` FAIL from
`subprocess`), same wrong verdict (a machine fact printed as a compile bug),
and it will look like a regression in whatever module that suite covers.

## Expected

A run bound that separates the two states a harness has to tell apart:

* a child that is alive but not scheduled (starved) is a fact about the
  machine and must not fail the test, whatever the machine's load;
* a child that is spinning is a verdict on the image and must fail quickly.

CPU time is the axis that separates them; see `run_program` and its three
self-tests in `test_runner.py` (a `SIGSTOP`ped child passes, a spinner is
caught by CPU in ~1 s, a blocked child is stopped by the wall backstop).

## Exact next step

Per suite, not tree-wide, because the CPU budget must be sized from that
suite's own worst healthy case (a compiled snippet is 0.01-0.15 s; a formal
hostmod run is not):

1. Pick a suite that runs compiled images (`modcache`, `gimplegenerators`,
   `gimple-async-runner`, the pydiff corpora, the formal hostmods).
2. Time its slowest healthy execution on an idle box. Set `cpu_s` to ~100x
   that, and a `wall_s` backstop above the worst load the gate has shown for
   that job and below its job timeout.
3. Replace the `subprocess.run(..., timeout=RUN_TIMEOUT)` call sites with
   `exec_budget.run_program(...)`; the failure message then says which bound
   fired and whether it is a verdict on the image or on the machine.
4. Do NOT "fix" it by raising `RUN_TIMEOUT_S` globally: that trades every
   suite's wedge detection for a larger guess about the machine's load.

Separately, the gate's own oversubscription (memslot bounds memory, not CPU;
`-j18` plus fanout children can be more runnable processes than cores) is
nobody's lane yet. Until that is bounded, every wall-clock budget in the tree
is a load-reachability bet; the CPU-bound run is the local answer.

## Status (2026-12-10, second round)

**Partial, still open. Three suites now CPU-bounded.**

Landed this round:

* `exec_budget.run_captured(argv, *, env, cwd, cpu_s, wall_s, subject)` is the
  one place a run is captured under the CPU bound and returned as a
  `subprocess.CompletedProcess` with decoded streams. It replaces the local
  `run_bounded` that `test_formal_argparse.py` had, so there is one helper and
  not two.
* `test_formal_imports.py` (suite `formal-imports`): all 5 wall run sites
  (`RUN_TIMEOUT_S` on `subprocess.run`, the CPython oracle, and the `git`
  reference read) now go through `run_captured`. Pin
  `test_every_run_is_cpu_bounded`, registered in `TESTS`. Measured: HEAD's file
  has 5 wall run sites (AST, lines 242, 2855, 2911, 4525, 5510); the worktree
  has 0, and the pin reports PASS.
* `python3 test_formal_imports.py` under `memslot --gb 8`: PASS=82 FAIL=14.
  Those 14 are build and classification assertions on the formal backend, and
  `test_formal_time.py`'s stale closure row, not run timeouts. Not measured
  against HEAD in this round, so they are recorded as pre-existing by
  inspection, not by baseline run.
* `test_formal_argparse.py` still 11/0 after the helper moved (peak under
  `memslot --gb 8`).

Remaining, AST count at HEAD + this round (`timeout=RUN_TIMEOUT_S`/`RUN_TIMEOUT`
keyword, any call): **360 sites across 162 files.** Largest:

    test_gimple.py                          59
    test_gimple_generator_runner.py         12   (suite gimplegenerators; gate-claimed)
    test_gimple_runner.py                   11   (suite gimplerunner; SUITE_gimplerunner claimed)
    test_formal_run.py                      10
    test_formal_os.py                        7
    test_formal_admitted.py                  4
    test_formal_bracketed_method_field_set.py 4
    test_link_mode.py                        4

Not wall-bounded at all (a separate gap, not counted above): unbounded
`subprocess.run(["otool", ...])`, `codesign`, and `Popen` sites in
`test_formal_imports.py` that have no `timeout=`. Those are short host tools,
not compiled images, but a wedged one has no bound either.

Next step: convert the next file in the list above, then the rest, each sized
from its own worst healthy case. Then the tree-wide pin.


### Third round (2026-12-10): `test_link_mode.py` converted, shared pin walker

Landed:

* `exec_budget.wall_timeout_lines(tree, exempt=NON_RUN_BUDGET_NAMES)` is the
  one AST walk behind the per-file pins: the line numbers of every call that
  passes a wall `timeout=` (a bare name in `exempt`, i.e. a compile/link
  budget, is not counted). `test_formal_argparse.py`'s pin now calls it
  instead of its own copy of the walk.
* `test_link_mode.py` (suite `linkmode`): all 4 wall run sites (the linked
  program twice, the CPython baseline, and one more linked-program run) now go
  through `run_captured`. Pin `test_every_run_is_cpu_bounded` registered in
  `CASES`. The walk on HEAD's file returns lines `[74, 104, 2690, 2945]` (FAIL);
  the worktree returns `[]` (PASS).
* Measured, quick tests only: `python3 test_link_mode.py` under
  `memslot --gb 8`: 66 passed, 0 failed, peak 0.9 GB. `python3
  test_formal_argparse.py` under the same: 11/0, peak 0.7 GB.

Not done, and the reason the doc stays: the tree-wide pin is not yet green.
`wall_timeout_lines` over `test_*.py` and `tools/*.py` finds 685 `timeout=`
keywords in 304 files, a broader count than the run-only count above because
it also catches waits and any non-named budget. Largest, for the next session:
`test_gimple.py` 59, `test_gimple_runner.py` 20 (`gimplerunner`, claimed),
`test_formal_core_hostmods.py` 17, `tools/suite.py` 16 (the suite's own job
timeouts; review before converting), `test_gimple_generator_runner.py` 12
(`gimplegenerators`, claimed), `test_module_globals_compiled.py` 10,
`test_formal_run.py` 10, `test_metal_codegen.py` 9. Files whose run sites are
claimed by another gate lane (`formal-os`, `formal-time`, the `gimple*` suites)
were left alone. `test_formal_imports.py`'s pin keeps its own
`wait()`-exempting rule and was not switched to the shared walk, for that
reason.

### First round (earlier 2026-12-10)

**Two suites converted (`gimple-async-runner`, `formal-argparse`), the rest still open.**

Landed:

* `exec_budget.run_program` takes `pass_fds=`, forwarded to `Popen`, and an
  `on_start` that raises now kills the child rather than leaving it running.
  Both are needed to run the socket-driven async rows through the CPU-bounded
  path (the child must inherit an fd, and a delayed write has to happen after
  the child is live and before it is waited on).
* `test_gimple_async_runner.py` (suite `gimple-async-runner`): all 7 run sites
  that passed `timeout=RUN_TIMEOUT_S` to `subprocess.run` / `communicate` now
  go through `run_program`. Its header comment says so.
* Regression pin `_run_children_are_cpu_bounded` in that file. It walks the
  file's own AST and fails on any call passing a run budget as a wall
  `timeout=`. Measured: HEAD version 7 sites (FAIL), worktree 0 (PASS).

* `test_formal_argparse.py` (suite `formal-argparse`): all 6 child runs (the
  compiled argparse images and the CPython oracle) go through a local
  `run_bounded` -> `exec_budget.run_program`, which returns the same
  `CompletedProcess` shape so no assertion changed. Pin
  `test_every_run_is_cpu_bounded` (AST walk; the only wall `timeout=` allowed is
  `COMPILE_TIMEOUT_S`). Measured: the pin on HEAD's file reports 6 wall run
  sites (FAIL); the worktree reports 0. `python3 test_formal_argparse.py`
  under `memslot --gb 8`: 11 PASS, 0 FAIL, peak 0.7 GB.

Still open (AST count, `timeout=RUN_TIMEOUT_S`/`RUN_TIMEOUT` as a keyword,
recounted 2026-12-10 after the argparse conversion): 365 sites across 163
files. The largest:

    test_gimple.py                          59
    test_gimple_generator_runner.py         12   (suite gimplegenerators; gate-claimed, not touched)
    test_gimple_runner.py                   11   (suite gimplerunner)
    test_formal_run.py                      10
    test_formal_os.py                        7
    test_formal_imports.py                   5
    test_formal_admitted.py                  4

Each file must be sized from its own healthy worst case (the CPU budget is
still the shared `RUN_CPU_BUDGET_S`, 10 s, which the async rows fit with a wide
margin, but has not been measured per suite on an idle box).

Measured on the same tree: two runs of `test_gimple_async_runner.py`. The
run that finished 41/0 is the one this commit describes. The other 39/2 run
(its process started after the edit) failed two rows that are not run
timeouts: `three_level_composition_chain_timing_is_additive` measured 86 s
against a `[0.05, 1.5]` s window, and `await_forward_reference_now_supported_
via_second_pass` measured 57 s against `[0.045, 1.0]` s. Those rows assert
an ELAPSED WALL WINDOW of their own, so converting the run to `run_program`
does not make them load-proof. They are the same defect in a second place:
the upper bound of a timing assertion is a claim about the machine. Not fixed
here; the next step for those rows is to assert the timer's lower bound
(the await really suspended) and drop the load-sensitive upper bound, or
bound it by CPU time. Recorded so the next session does not read a red there
as a compile bug.

## Done when

The pin in `test_gimple_async_runner.py` generalises: a tree-wide version of
`_run_children_are_cpu_bounded` (AST walk over every `test_*.py` and
`tools/*.py`, zero wall run sites) passes. Only then is this doc deleted.
