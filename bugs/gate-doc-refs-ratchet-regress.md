# Gate: doc-refs-ratchet-regress is red on master

**Job:** `doc-refs-ratchet-regress`. Filed by the full gate at `cf4aa5a367`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs-ratchet-regress`), then fix the cause.

## Gate ledger

- **Last known working:** `d688f4bd33` integrate bug-land-gir-selfhost-worklist-part9-par
- **First known not working:** `8d83cab2cd` integrate fix-rescue-bootstrap-stage2-dumps-fire-main-py
- **Seen red in the full gate at:** `cf4aa5a367` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-cf4aa5a3.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs-ratchet-regress.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
