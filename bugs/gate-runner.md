# Gate: runner is red on master

**Job:** `runner`. Filed by the full gate at `8676ef1bd6`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

## Root cause (2026-12-09, worker fix-gate-runner): load-induced run timeout, not a code defect

**The job passes alone on master.** Measured 2026-12-09 on work-8771
(branch `work/fix-gate-runner`, tree == master's code for every file the job
touches): `python3 test_runner.py` under memslot — **17/17, exit 0**, peak
0.3 GB, whole suite ~100 s. The failing case alone (`test_simple.mojo`):
compile 1.7 s, run 0.15 s, rc=0, correct output. The full job wrapper passed
too: work-verify ran `tools/suite.py runner` (suite → memcap → checked_run →
test_runner.py) at `4f0c9337a` — the failing merge's direct parent — on
2026-12-09 19:21: ok, 102.3 s, exit 0. And the job was green in every other
gate of 2026-12-09 (11 of 12; only `8676ef1bd6` is red — see
build/suite-timings.jsonl in work-verify).

**The gate failure itself, recovered from the CAS check store** (the gate's
build/suite.log was overwritten by the later single-job run; the published
record is `~/.gmojo/cas/check/6c3e787fd88ead9f9492218c3e0cb6f00091dde4.json`,
mtime 2026-12-09T18:11:46, returncode 1 — the cas store has no GC, so it
persists):

    PASS  simple_return
    ...            (16 cases pass)
    FAIL  test_simple_mojo: Command '['/var/.../tmpyf80trkd.exe']' timed out after 120 seconds
    Results: 16 passed, 1 failed

The 120 s is `exec_budget.RUN_TIMEOUT_S` (`EXE_TIMEOUT_S = RUN_TIMEOUT_S` in
test_runner.py). `test_simple.mojo` runs in 0.15 s when healthy — the budget
is ~800x the healthy case, and the gate's load reached it anyway. This is the
documented load-failure class, in `exec_budget.py`'s own words: "under `-j18`
with the machine-wide memslot queue a single `gcc -fgimple` or a single
process launch can exceed a budget sized for a program that runs in
milliseconds" — the same job failed a gate the same way in 2026-09 with a
10 s budget, on `int_is_64bit`, while passing 17/17 alone. Corroborating load
facts from the gate run itself: the job took 726 s against the healthy ~100 s
(7x, and 11:30 in the last-working gate at `a160dc94f4` — the job is simply
slow under contention); the machine sat at 96/96 GB reserved with long
memslot queues (verify-8676ef1b.log lines 8-62); and the failing merge
`8676ef1bd6` touched no runner-related code at all (formal-bridge test files
and bug docs only — `git show 8676ef1bd6 --stat`).

**The failing case's transient history** (every CAS check record with
returncode != 0, 2026-11-28..12-09): `nested_float_list` genuine codegen
failures 11-28..12-05 (a real bug, fixed; green in every run since);
`test_simple.mojo` file-not-found and whole-suite undefined-symbols on
11-30..12-01 (environment: runs from a different checkout,
/Users/mrs/net/gcc/gcc, where the corpus file was absent); one
`test_simple_mojo` SIGSEGV (rc=139) on 12-07 14:22, never repeated in any
gate since; the 12-09 run timeout above. Nothing in the history indicts the
current tree — the case is sound today and has been for a week.

Per the worker task ("a job that passes alone on master is a load problem,
say so and stop"), this worker stopped here: the job stays `disabled=` and
this doc stays as its switch; no code or registration was changed.

## Fix (2026-12-09, worker bug-gate-runner-2): the bound was on the wrong axis

The controller's decision among the three options below was "fix the root
cause", and the root cause is not the number 120 — it is that a WALL-CLOCK
budget for a run is a claim about the machine, and the gate's load is not
bounded by anything the test can know. Raising 120 to any larger constant only
moves the guess.

A run's two relevant states are separable on CPU time, which load does not
inflate:

  * STARVED — alive but not scheduled. It accumulates CPU only as fast as it
    gets service, so a CPU bound far above the healthy case is unreachable at
    any system load. That is a fact about the machine and must not be reported
    as a verdict on the compiled image.
  * WEDGED — spinning in the image. It burns CPU as fast as the scheduler lets
    it and reaches the CPU bound whatever the load. That is a real failure.

Landed:

  * `exec_budget.run_program` — runs one child under `RLIMIT_CPU` (the
    kernel's own meter, SIGXCPU at the soft limit and SIGKILL at the hard one,
    so a spun child cannot escape; the same mechanism `formal/lean.py` uses for
    a proof) plus a 1500 s wall BACKSTOP that only stops a child which consumes
    no CPU at all. It raises `BudgetExceeded` naming which bound fired and
    whether that is a verdict on the image or on the machine.
  * `test_runner.py` executes every corpus image through it (10 s of CPU is a
    wedge; the corpus's healthy case is 0.01-0.15 s) instead of the 120 s wall
    budget, and adds four harness self-tests that pin the behaviour, the
    stopped-child case being the 2026-12-09 failure made deterministic.
  * the `runner` registration drops `disabled=` and its own 1800 s timeout:
    its 102 s healthy pass and 726 s loaded pass are inside
    `DEFAULT_JOB_TIMEOUT_S` (3600), which is now only its outer, labelled hang
    detector.

## Done when

`python3 tools/memslot.py --gb 8 --label x -- python3 test_runner.py` reports
`21 passed, 0 failed` (the 17 corpus cases plus the four new harness cases),
and the registry has no `runner` entry in the disabled section.

## Decision left to the controller

The remaining work is a registration decision, not a code fix:

1. **Re-enable as-is** — drop `disabled='bugs/gate-runner.md'` from the
   `runner` registration in tools/suite.py and `git rm` this doc in the same
   commit (the doc's own fix path). The job then runs in the next full gate.
   Risk: it is load-sensitive — one gate in twelve reached its run budget —
   so a heavily loaded future gate can flake it red again; that red would be
   this same finding, not a regression.
2. **Re-enable after raising the run budget** — the same, plus raising
   `RUN_TIMEOUT_S` in exec_budget.py. Caveat: that constant is the run budget
   for ~180 files across the tree (measured 2026-12-09: 181 files reference
   it) and exists to catch genuine wedges; 120 s is already ~800x the healthy
   case, so trading wedge-detection for load-reachability is an owner's call,
   and the file is outside this job's claim area.
3. **Leave disabled** until the load story (gate parallelism vs per-child
   budget sizing) is settled elsewhere.

## Gate ledger

- **Last known working:** `a160dc94f4` integrate fix-gate-doc-refs
- **First known not working:** `8676ef1bd6` integrate bug-formal-bridge-bigbody-image-pins-sta
- **Seen red in the full gate at:** `8676ef1bd6` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-8676ef1b.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-runner.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
