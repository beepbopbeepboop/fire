# Gate: formal-sweep-truth is red on master

**Job:** `formal-sweep-truth`. Filed by the full gate at `af228f61dd`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-sweep-truth`), then fix the cause.

## Gate ledger

- **Last known working:** `c57b6813a0` integrate bug-land-formal-x86-endtoend-memory-ceil-11
- **First known not working:** `c9b1f5143f` integrate bug-formal-x86-endtoend-memory-ceiling-o
- **Seen red in the full gate at:** `af228f61dd` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-af228f61.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-sweep-truth.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
