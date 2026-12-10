# Gate: module-global-attr-read is red on master

**Job:** `module-global-attr-read`. Filed by the full gate at `915b1c89d3`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py module-global-attr-read`), then fix the cause.

## Gate ledger

- **Last known working:** `8676ef1bd6` integrate bug-formal-bridge-bigbody-image-pins-sta
- **First known not working:** `d93832ca3a` integrate bug-driver-build-link-failure-falls-back
- **Seen red in the full gate at:** `915b1c89d3` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-915b1c89.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-module-global-attr-read.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
