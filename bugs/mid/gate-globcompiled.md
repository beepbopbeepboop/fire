# Gate: globcompiled is red on master

**Job:** `globcompiled`. Filed by the full gate at `98ac35f5d7`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py globcompiled`), then fix the cause.

## Gate ledger

- **Last known working:** `12ce879b62` integrate fix-replan-gate-native-dumpfull
- **First known not working:** `d516000d88` integrate bug-land-mid-gir-type-solver-2
- **Seen red in the full gate at:** `98ac35f5d7` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-98ac35f5.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/mid/gate-globcompiled.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
