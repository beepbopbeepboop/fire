# Gate: formal-link-accounting is red on master

**Job:** `formal-link-accounting`. Filed by the full gate at `3ab1f88319`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-link-accounting`), then fix the cause.

## Gate ledger

- **Last known working:** `6196455bc6` integrate fix-gate-formal-host-import-shapes
- **First known not working:** `931de31fa5` Merge branch 'master' of up:net/chatgpt/claude/mojo-reference
- **Seen red in the full gate at:** `3ab1f88319` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-3ab1f883.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-link-accounting.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
