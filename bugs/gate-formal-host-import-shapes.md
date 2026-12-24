# Gate: formal-host-import-shapes is red on master

**Job:** `formal-host-import-shapes`. Filed by the full gate at `b6244f945f`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-host-import-shapes`), then fix the cause.

## Gate ledger

- **Last known working:** `38f04d7c15` integrate bug-mid-codegen-struct-module-formats-re
- **First known not working:** `b6244f945f` integrate bug-codegen-generator-ctor-calls-miss-ca
- **Seen red in the full gate at:** `b6244f945f` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-b6244f94.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-host-import-shapes.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
