# Gate: formal-host-import-shapes is red on master

**Job:** `formal-host-import-shapes`. Filed by the full gate at `48d0d3e7ed`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-host-import-shapes`), then fix the cause.

## Gate ledger

- **Last known working:** `d16e74c077` integrate fix-proof-bug-land-ptrreg-boxed-str
- **First known not working:** `2a02729792` Merge branch 'master' of /Users/mrs/net/chatgpt/claude/mojo-reference2/../mojo-reference
- **Seen red in the full gate at:** `48d0d3e7ed` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-48d0d3e7.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-host-import-shapes.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
