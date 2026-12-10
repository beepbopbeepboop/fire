# Gate: pydiff-ratchet is red on master

**Job:** `pydiff-ratchet`. Filed by the full gate at `8676ef1bd6`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py pydiff-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `a160dc94f4` integrate fix-gate-doc-refs
- **First known not working:** `8676ef1bd6` integrate bug-formal-bridge-bigbody-image-pins-sta
- **Seen red in the full gate at:** `8676ef1bd6` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-8676ef1b.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-pydiff-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
