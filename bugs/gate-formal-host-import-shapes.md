# Gate: formal-host-import-shapes is red on master

**Job:** `formal-host-import-shapes`. Filed by the full gate at `6ecdfabe92`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-host-import-shapes`), then fix the cause.

## Gate ledger

- **Last known working:** `02ba526ceb` integrate bug-mid-gir-selfhost-worklist-part4-part-5
- **First known not working:** `4ff3ac8807` integrate bug-gate-run-wall-budget-still-load-reac-2
- **Seen red in the full gate at:** `6ecdfabe92` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-6ecdfabe.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-host-import-shapes.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
