# Gate: gimple-lint is red on master

**Job:** `gimple-lint`. Created when branch `master` (task `master`) turned the gate red.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

It is red on `master`: reproduce it there (`python3 tools/suite.py gimple-lint`), then fix the cause. Do not skip or mark the test.

## Gate ledger

- **Last known working:** `aebf24d3eb` integrate bug-land-fix-rescue-formal-x86-endtoend-4
- **First known not working:** `1fa1a3e6a3` CODEGEN linked-list Item 2 (partial): repr() via write_repr_to/write_to through memory-backed writer word
- **Seen red in the full gate at:** `a24c772126` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-a24c7721.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-gimple-lint.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
