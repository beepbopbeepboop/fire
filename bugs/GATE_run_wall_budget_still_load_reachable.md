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
