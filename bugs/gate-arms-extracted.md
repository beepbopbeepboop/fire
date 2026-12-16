# Gate: arms-extracted is red on master

**Job:** `arms-extracted`. Filed by the full gate at `3ab1f88319`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py arms-extracted`), then fix the cause.

## Gate ledger

- **Last known working:** `6196455bc6` integrate fix-gate-formal-host-import-shapes
- **First known not working:** `d3d73fdf1f` land: a20n467 summarize_stats DONE full (byte-identical output, doc deleted)
- **Seen red in the full gate at:** `3ab1f88319` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-3ab1f883.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-arms-extracted.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
