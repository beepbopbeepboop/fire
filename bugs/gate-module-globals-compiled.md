# Gate: module-globals-compiled is red on master

**Job:** `module-globals-compiled`. Filed by the full gate at `709a2ef119`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py module-globals-compiled`), then fix the cause.

## Gate ledger

- **Last known working:** `e6d59731fd` integrate bug-land-fix-rescue-formal-arm64-instruc
- **First known not working:** `709a2ef119` Merge branch 'master' into integ
- **Seen red in the full gate at:** `709a2ef119` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-709a2ef1.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-module-globals-compiled.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
