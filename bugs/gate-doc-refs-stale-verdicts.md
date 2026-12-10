# Gate: doc-refs-stale-verdicts is red on master

**Job:** `doc-refs-stale-verdicts`. Filed by the full gate at `a919d90d6d`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs-stale-verdicts`), then fix the cause.

## Gate ledger

- **Last known working:** `08c1b36bde` integrate fix-gate-doc-refs
- **First known not working:** `5396237d28` integrate fix-replan-formal-pep750-tstring-proof-model
- **Seen red in the full gate at:** `a919d90d6d` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-a919d90d.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs-stale-verdicts.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
