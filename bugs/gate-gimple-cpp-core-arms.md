# Gate: gimple-cpp-core-arms is red on master

**Job:** `gimple-cpp-core-arms`. Filed by the full gate at `b11f1eed69`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py gimple-cpp-core-arms`), then fix the cause.

## Gate ledger

- **Last known working:** `48d0d3e7ed` integrate fix-gate-gimple-cpp-core-arms
- **First known not working:** `4a460dfff5` Merge branch 'gir-perf2'
- **Seen red in the full gate at:** `b11f1eed69` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-b11f1eed.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-gimple-cpp-core-arms.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
