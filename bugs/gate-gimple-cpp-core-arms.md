# Gate: gimple-cpp-core-arms is red on master

**Job:** `gimple-cpp-core-arms`. Filed by the full gate at `d16e74c077`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py gimple-cpp-core-arms`), then fix the cause.

## Gate ledger

- **Last known working:** `264098acae` integrate fix-gate-ptrreg
- **First known not working:** `5ff26875cb` stack-landall6: land 1 stacked a20 DONE branch (owner-directed land-all; gate follows in this session)
- **Seen red in the full gate at:** `d16e74c077` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-d16e74c0.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-gimple-cpp-core-arms.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
