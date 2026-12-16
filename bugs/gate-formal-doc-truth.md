# Gate: formal-doc-truth is red on master

**Job:** `formal-doc-truth`. Filed by the full gate at `3b864ca4fd`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-doc-truth`), then fix the cause.

## Gate ledger

- **Last known working:** `fe35f92b3e` integrate fix-proof-bug-gate-modcache
- **First known not working:** `7a3c188c7f` integrate bug-gate-pydiff-ratchet
- **Seen red in the full gate at:** `3b864ca4fd` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-3b864ca4.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-doc-truth.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
