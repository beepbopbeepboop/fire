# Gate: asyncio-run-module-scope is red on master

**Job:** `asyncio-run-module-scope`. Filed by the full gate at `b11f1eed69`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py asyncio-run-module-scope`), then fix the cause.

## Gate ledger

- **Last known working:** `48d0d3e7ed` integrate fix-gate-gimple-cpp-core-arms
- **First known not working:** `d068a353fc` land xhard stack: 25 parked lanes (work/a20-landall-xhard1)
- **Seen red in the full gate at:** `b11f1eed69` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-b11f1eed.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-asyncio-run-module-scope.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
