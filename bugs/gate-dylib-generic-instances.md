# Gate: dylib-generic-instances is red on master

**Job:** `dylib-generic-instances`. Filed by the full gate at `3ab1f88319`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py dylib-generic-instances`), then fix the cause.

## Gate ledger

- **Last known working:** `bec8246dbd` integrate fix-rescue-gate-formal-doc-truth
- **First known not working:** `2f5b172ec1` Fix stdlib dylib build: string pool forward declarations, variadic function signatures, and multiple definition errors
- **Seen red in the full gate at:** `3ab1f88319` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-3ab1f883.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-dylib-generic-instances.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
