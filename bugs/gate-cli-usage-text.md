# Gate: cli-usage-text is red on master

**Job:** `cli-usage-text`. Filed by the full gate at `1742f2d0db`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py cli-usage-text`), then fix the cause.

## Gate ledger

- **Last known working:** `d688f4bd33` integrate bug-land-gir-selfhost-worklist-part9-par
- **First known not working:** `8d83cab2cd` integrate fix-rescue-bootstrap-stage2-dumps-fire-main-py
- **Seen red in the full gate at:** `1742f2d0db` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-1742f2d0.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-cli-usage-text.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
