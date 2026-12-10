# GATE: a gate job's failure transcript is destroyed by the next gate run

Filed 2026-12-10 by the `bug-gate-ptrreg` worker.

## What happened

The gate filed the `ptrreg` job red at `6dbfea49f4` and its bug doc said to
"reproduce on master, then fix the cause". Reproducing was impossible from the
evidence that survives a gate:

- The per-commit screen log (`work-verify/verify-6dbfea49.log`) keeps only
  `FAIL  ptrreg (67s) exit 1` — no output.
- The per-job transcript ("the complete output of anything that failed", per
  the suite docs) went to `work-verify/build/suite.log`, and that file is
  rewritten by every subsequent `tools/suite.py` run. By the time this doc was
  worked the file held a later gate's run, so the failure text — the one thing
  that says *which* of the 40 cases, or which compiler, failed — was gone.

The measurements this lane could still make did not reproduce a source
regression at all: `test_ptr_registry.py` is green at HEAD (40/40), green with
the runtime sources checked out from `6dbfea49f4` itself, and the runtime,
test and `build_config.py` are byte-identical between the "last known working"
`78332f15ea` and the "first known not working" `6dbfea49f4`. So the red was
either a machine event (a compiler killed under the 18-way gate load is the
best candidate: the harness reports a signal-killed `cc` as "harness did not
compile") or an ASan startup failure, and nothing in the surviving evidence can
tell those apart.

## What was expected

A red recorded in a `bugs/gate-<job>.md` ledger doc should be re-investigable a
day later: the job's output at the failing commit should still exist.

## Exact next step

Keep the transcript of a run that is not clean. In `tools/suite.py`'s log
object (the writer of `DEFAULT_LOG`), at the end of a run whose verdict has any
FAIL/TIMEOUT/RESOURCE/ERROR, copy the log to a name that identifies the run
rather than to a single rolling path — e.g. `build/suite-<git HEAD 9>.log`
(still gitignored), and print that path in the tail where it already prints
`log: build/suite.log`. A clean run keeps overwriting one file as today. The
existing `-o` flag already lets a caller choose a path; the gap is that nobody
sets it when the run is the gate, and the ledger's own doc template cites only
the screen log.

Home for the guard: `suite-self-test` (it owns the runner's self-checks; it is
itself disabled behind `bugs/gate-suite-self-test.md` today), asserting that a
run given a non-clean verdict leaves a transcript at the announced path after a
*second* run has started.
