# Gate: ptrreg is red on master

**Job:** `ptrreg`. Filed by the full gate at `3b5057b708`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py ptrreg`), then fix the cause.

## Gate ledger

- **Last known working:** `9df7774cb4` integrate bug-formal-arm64-proof-gen-step-conds-dr
- **First known not working:** `3b5057b708` integrate bug-gate-selfhost-part1
- **Seen red in the full gate at:** `3b5057b708` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-3b5057b7.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-ptrreg.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
