# Gate: formal-bracketed-method-field-set is red on master

**Job:** `formal-bracketed-method-field-set`. Filed by the full gate at `6ecdfabe92`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-bracketed-method-field-set`), then fix the cause.

## Gate ledger

- **Last known working:** `02ba526ceb` integrate bug-mid-gir-selfhost-worklist-part4-part-5
- **First known not working:** `a1fcbd1a1f` integrate fix-gate-stdlib-syntax-quick-bench-math
- **Seen red in the full gate at:** `6ecdfabe92` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-6ecdfabe.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-bracketed-method-field-set.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
