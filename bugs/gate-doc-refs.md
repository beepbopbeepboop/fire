# Gate: doc-refs is red on master

**Job:** `doc-refs`. Filed by the full gate at `847f30dc58`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs`), then fix the cause.

## Gate ledger

- **Last known working:** `c9bcb9cb40` integrate bug-gate-doc-refs-ratchet-regress
- **First known not working:** `847f30dc58` integrate fix-gate-type-string-ratchet
- **Seen red in the full gate at:** `847f30dc58` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-847f30dc.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
