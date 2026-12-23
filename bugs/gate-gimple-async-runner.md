# Gate: gimple-async-runner is red on master

**Job:** `gimple-async-runner`. Filed by the full gate at `83133fdc10`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py gimple-async-runner`), then fix the cause.

## Gate ledger

- **Last known working:** `ddb0dad0e1` integrate fix-proof-bug-gate-linked-list-check-bounds-2
- **First known not working:** `83133fdc10` integrate bug-mid-codegen-method-unexpected-keywor
- **Seen red in the full gate at:** `83133fdc10` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-83133fdc.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-gimple-async-runner.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
