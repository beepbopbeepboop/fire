# Gate: formal-sweep-truth is red on master

**Job:** `formal-sweep-truth`. Filed by the full gate at `977999923c`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-sweep-truth`), then fix the cause.

## Gate ledger

- **Last known working:** `915b1c89d3` integrate bug-gpu-offload-validation-nvidia-part5
- **First known not working:** `e3a1c653bf` integrate bug-mid-formal-pep750-tstring-proof-mode
- **Seen red in the full gate at:** `977999923c` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-97799992.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-sweep-truth.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
