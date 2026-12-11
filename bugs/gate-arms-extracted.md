# Gate: arms-extracted is red on master

**Job:** `arms-extracted`. Filed by the full gate at `d4f22d0475`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py arms-extracted`), then fix the cause.

## Gate ledger

- **Last known working:** `2d2d86707d` integrate bug-gir-selfhost-worklist-part4-part1-pa
- **First known not working:** `603465316c` integrate bug-land-gate-native-dumpfull-part8-part-2
- **Seen red in the full gate at:** `d4f22d0475` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-d4f22d04.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-arms-extracted.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
