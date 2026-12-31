# Gate: bootstrap-stage2-cc — make the stage1 .ci compile and link to stage2/mojo

**Area:** bootstrap / gate registration for the `bootstrap-stage2-cc` job.
Split from `bugs/hard/gate-bootstrap-stage2-cc.md` (hard — no slot: opus).

## Goal

`bootstrap-stage2-cc` compiles `stage1/fire.ci` with `gcc -O0 -fgimple` (plus
the runtime sources and, when present, the C++ coroutine companion) into
`stage2/mojo` (`Makefile` target `stage2/mojo`; suite job `bootstrap-stage2-cc`
in `tools/suite.py`). The full gate at `d0c0a1cc57` recorded it as
`FAIL bootstrap-stage2-cc (18s) exit 2` (log
`/Users/mrs/net/chatgpt/claude/work-verify/verify-d0c0a1cc.log`). The job's
registration in `tools/suite.py` currently carries no `disabled=` marker; it
depends on `bootstrap-stage1-transitive`, which is itself disabled by
`bugs/gate-bootstrap-stage1-transitive.md`, so the job cannot be attempted
until that upstream gate bug is resolved.

After `bugs/gate-bootstrap-stage1-transitive.md` is resolved and
`bootstrap-stage1-transitive` is green (so a fresh `stage1/fire.ci` exists),
reproduce `bootstrap-stage2-cc` on master, capture the first gcc/link error,
and fix the cause so the compile+link completes. Do not re-silence the job
with `disabled=` and do not skip the test; if the failure is actually an
upstream stage1 artifact problem, record that in this doc's status and keep
the dependency explicit rather than papering over it.

## Acceptance

- `python3 tools/suite.py bootstrap-stage2-cc` exits 0 on master once
  `bootstrap-stage1-transitive` is green (the dependency is satisfied).
- The `stage2/mojo` artifact is produced by the Makefile recipe
  (`stage2/mojo: stage1/fire.ci ...`) without a gcc compile or link error.
- `bugs/hard/gate-bootstrap-stage2-cc.md` remains the original tracker until
  the job is green on master; this part is done when the compile/link failure
  itself is fixed.

## Done when

With the stage1 prerequisite available, run the job's own quick test under the
memory wrapper (the compile peaks ~4.1 GB; `small`/8 GB reservation is the
registered class):

    python3 tools/memslot.py --gb 8 --label stage2-cc -- python3 tools/suite.py bootstrap-stage2-cc

and confirm it reports the job passing (exit 0).
