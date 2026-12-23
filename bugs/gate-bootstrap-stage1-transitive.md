# Gate: bootstrap-stage1-transitive is red on master

**Job:** `bootstrap-stage1-transitive`. Filed by the full gate at `50a8a80bd4`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py bootstrap-stage1-transitive`), then fix the cause.

## Gate ledger

- **Last known working:** `b11f1eed69` Merge branch 'master' into integ
- **First known not working:** `5aaf68fbb0` land: a20n236 dict spread into nested closure binds by name, doc deleted (full)
- **Seen red in the full gate at:** `50a8a80bd4` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-50a8a80b.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-bootstrap-stage1-transitive.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.

## Status 2026-12-22 (measured at `cff876584`, type solver S4/S5/S6 default ON)

Ran `MEMLIMIT_GB=40 make bootstrap` in a scratch worktree with the `disabled=` markers on this job and on
`bootstrap-stage2-dumps` removed (not committed). `bootstrap-stage1-transitive` FAILS in 2201 s (peak 15.7 GB, exit 0):
the reject regex matches. `stage1/fire.ci` has **0 refused units** and **70 distinct `unavailable in compiled mode` stubs**.
None of the 70 is absent from the stub set of a type-solver-flags-off self-host build (2026-12-21), so the flip adds no stub;
the job's red is the stubs themselves. Stages 2 and 3 and `bootstrap-verify` were skipped behind it: **byte identity is
still unmeasured**. Next step: resolve the 70 stubs
(`grep -o '[A-Za-z_.0-9]*: unavailable in compiled mode' stage1/fire.ci | sort -u`).
