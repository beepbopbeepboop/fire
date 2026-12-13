# Gate: formal-read-before-store is red on master

**Job:** `formal-read-before-store`. Filed by the full gate at `219904b914`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-read-before-store`), then fix the cause.

## Gate ledger

- **Last known working:** `34bd2525f0` integrate fix-gate-doc-refs
- **First known not working:** `219904b914` integrate fix-replan-formal-x86-endtoend-memory-ceiling-over8
- **Seen red in the full gate at:** `219904b914` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-219904b9.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-read-before-store.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
