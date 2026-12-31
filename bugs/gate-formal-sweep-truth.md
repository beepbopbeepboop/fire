# Gate: formal-sweep-truth is red on master

**Job:** `formal-sweep-truth`. Filed by the full gate at `2361498605`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-sweep-truth`), then fix the cause.

## Gate ledger

- **Last known working:** `bb5c5b23a6` integrate fix-gate-type-string-ratchet
- **First known not working:** `8ed3492a5f` integrate bug-land-formal-conditional-call-after-a-4
- **Seen red in the full gate at:** `2361498605` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-23614986.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-sweep-truth.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
