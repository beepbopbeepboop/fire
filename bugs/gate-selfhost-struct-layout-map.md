# Gate: selfhost-struct-layout-map is red on master

**Job:** `selfhost-struct-layout-map`. Filed by the full gate at `a919d90d6d`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py selfhost-struct-layout-map`), then fix the cause.

## Gate ledger

- **Last known working:** `08c1b36bde` integrate fix-gate-doc-refs
- **First known not working:** `cc7c386d2d` integrate bug-gpu-offload-validation-nvidia-part2
- **Seen red in the full gate at:** `a919d90d6d` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-a919d90d.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-selfhost-struct-layout-map.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
