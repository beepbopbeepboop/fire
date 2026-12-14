# Gate: extend-register-refusal is red on master

**Job:** `extend-register-refusal`. Filed by the full gate at `b11f1eed69`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py extend-register-refusal`), then fix the cause.

## Gate ledger

- **Last known working:** `48d0d3e7ed` integrate fix-gate-gimple-cpp-core-arms
- **First known not working:** `78c87dce1c` Merge master into gir-reg (worklist: keep both Status sets)
- **Seen red in the full gate at:** `b11f1eed69` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-b11f1eed.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-extend-register-refusal.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
