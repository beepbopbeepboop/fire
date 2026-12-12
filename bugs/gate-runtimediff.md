# Gate: runtimediff is red on master

**Job:** `runtimediff`. Filed by the full gate at `02ba526ceb`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py runtimediff`), then fix the cause.

## Gate ledger

- **Last known working:** `bf39133eab` integrate bug-gir-selfhost-worklist-part5-part1
- **First known not working:** `70c4c3f042` Merge branch 'gir-perf2'
- **Seen red in the full gate at:** `02ba526ceb` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-02ba526c.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-runtimediff.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
