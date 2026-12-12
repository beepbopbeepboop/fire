# Gate: codegen-mixed-kind-local is red on master

**Job:** `codegen-mixed-kind-local`. Filed by the full gate at `d688f4bd33`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py codegen-mixed-kind-local`), then fix the cause.

## Gate ledger

- **Last known working:** `5651de79d5` integrate bug-land-gate-run-wall-budget-still-load
- **First known not working:** `d688f4bd33` integrate bug-land-gir-selfhost-worklist-part9-par
- **Seen red in the full gate at:** `d688f4bd33` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-d688f4bd.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-codegen-mixed-kind-local.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
