SPLIT: gate-linked-list-reversed-part1, gate-linked-list-reversed-part2, gate-linked-list-reversed-part3, gate-linked-list-reversed-part4
# Gate: linked-list-reversed is red on master

**Job:** `linked-list-reversed`. Filed by the full gate at `288caa85c6`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py linked-list-reversed`), then fix the cause.

## Gate ledger

- **Last known working:** `e2d0904467` integrate fix-rescue-gate-check-silentnoop-lean-timeout-3
- **First known not working:** `46f5d4e359` Fix generic instantiation in stdlib dylib build
- **Seen red in the full gate at:** `288caa85c6` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-288caa85.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/hard/gate-linked-list-reversed.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
