# Gate: runner is red on master

**Job:** `runner`. Filed by the full gate at `aebf24d3eb`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py runner`), then fix the cause.

## Gate ledger

- **Last known working:** `87d957e844` integrate bug-codegen-none-in-word-field-reads-tru
- **First known not working:** not bisected: job did not run at 55144afbd1; cannot bisect
- **Seen red in the full gate at:** `aebf24d3eb` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-aebf24d3.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-runner.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
