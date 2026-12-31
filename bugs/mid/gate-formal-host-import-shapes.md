# Gate: formal-host-import-shapes is red on master

**Job:** `formal-host-import-shapes`. Filed by the full gate at `451a699b8e`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-host-import-shapes`), then fix the cause.

## Gate ledger

- **Last known working:** `28731ef79e` integrate: regenerate mojo/middle/rt_sigs.py from runtime/*.h
- **First known not working:** `224cbe1c37` integrate bug-interp-string-write-unsupported
- **Seen red in the full gate at:** `451a699b8e` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-451a699b.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/mid/gate-formal-host-import-shapes.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
