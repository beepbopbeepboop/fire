# Gate: formal-doc-truth is red on master

**Job:** `formal-doc-truth`. Filed by the full gate at `1e321a0003`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-doc-truth`), then fix the cause.

## Gate ledger

- **Last known working:** `4e67b89d28` integrate fix-proof-fix-gate-gates-bootstrap-not-off
- **First known not working:** `f1954c2046` integrate fix-rescue-gir-selfhost-worklist-part5
- **Seen red in the full gate at:** `1e321a0003` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-1e321a00.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-doc-truth.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
