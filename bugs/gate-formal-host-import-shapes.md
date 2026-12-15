# Gate: formal-host-import-shapes is red on master

**Job:** `formal-host-import-shapes`. Filed by the full gate at `bec8246dbd`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-host-import-shapes`), then fix the cause.

## Gate ledger

- **Last known working:** `1c0c4660ce` integrate bug-land-codegen-except-as-handler-body
- **First known not working:** `685b69eca3` integrate bug-land-codegen-percent-c-non-ascii-tru-2
- **Seen red in the full gate at:** `bec8246dbd` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-bec8246d.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-host-import-shapes.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
