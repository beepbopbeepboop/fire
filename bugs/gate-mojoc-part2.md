# mojoc: re-enable gate after walk-memo hang fix

**Area:** bootstrap / gate registration for the `mojoc` job.
Split from `bugs/hard/gate-mojoc.md` (hard — no slot: opus).

## Goal

`mojoc` builds the native compiler with
`python3 fire.py build fire.py -O2 -g0 -o mojoc` (a whole-closure self-compile;
see `tools/suite.py` test `mojoc`, mem=`module`, excl). The full gate at
`28731ef79e` recorded `FAIL mojoc ... exit 2` after 2160s (log
`/Users/mrs/net/chatgpt/claude/work-verify/verify-28731ef7.log`). The job's
registration in `tools/suite.py` currently carries
`disabled='bugs/hard/gate-mojoc.md'`, so the gate spends no time on it.

Known bracket (from the gate ledger):
- Last known working: `4d27a991d5` integrate bug-land-mid-codegen-dict-pop-no-default-5
- First known not working: `319081ae0e` Merge branch 'work/f-list' into work/merge

The identified hang cause was fixed on this branch (commit 294276ea3,
"fix: avoid walk-memo parent-chain blowup in Writable default synthesis"):
`synthesize_writable_defaults()` invalidated the mutated struct via
`_walk_ast_invalidate()`, which walked up the full parent chain and dropped
every ancestor's walk memo (including the module stmt list). In a large
whole-program self-host build this repeated drop-and-rebuild compounded into
catastrophic re-walks and the build hung until the time/memory limit. The fix
drops only the mutated struct's own stale memo entry and refreshes the stmt
list memo in place. The cheap reproducer `test_gate_mojoc_repro.py` passes on
current master.

Work required: confirm the full `mojoc` build is green now that the known hang
cause is fixed. If it passes, remove the `disabled='bugs/hard/gate-mojoc.md'`
argument from the `mojoc` test in `tools/suite.py` and delete
`bugs/hard/gate-mojoc.md` in the same commit. If it still fails, capture the
new failure mode (first error / timeout / signal), reduce it to a cheap
reproducer, and file that reproducer + diagnosis as a new bug doc (do not
re-silence the job with `disabled=` and do not skip the build).

## Acceptance

- `python3 tools/suite.py mojoc` completes successfully (exit 0).
- The `disabled='bugs/hard/gate-mojoc.md'` argument is removed from the `mojoc`
  test registration in `tools/suite.py`.
- `bugs/hard/gate-mojoc.md` is deleted in the same commit that re-enables the
  job (per the doc's own "delete it when the job is green on master" rule).
- `python3 test_gate_mojoc_repro.py` continues to pass (the known root cause
  stays fixed).

## Done when

- `python3 test_gate_mojoc_repro.py` (file: `test_gate_mojoc_repro.py`) passes.

Note: the full `python3 tools/suite.py mojoc` confirmation is required by
Acceptance but is a heavy whole-closure compile (mem=`module`, excl, whole
compiler closure); per project rules that confirmation is for the
integrator/owner gate, not a routine agent step. The worker fixing this part
must not "fix" by relaxing the gate, raising limits without evidence, or
skipping the build.
