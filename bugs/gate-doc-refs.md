# Gate: doc-refs is red on master

**Job:** `doc-refs`. Filed by the full gate at `ef23434fac`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs`), then fix the cause.

## Gate ledger

- **Last known working:** `522eb2eed7` integrate bug-codegen-plain-call-missing-required
- **First known not working:** `166f77a7cc` integrate fix-replan-formal-x86-endtoend-memory-ceiling-over8
- **Seen red in the full gate at:** `ef23434fac` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-ef23434f.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
