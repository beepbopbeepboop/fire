# Gate: doc-refs is red on master

**Job:** `doc-refs`. Filed by the full gate at `90778e0117`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs`), then fix the cause.

## Gate ledger

- **Last known working:** `98ac35f5d7` integrate bug-land-mid-gate-run-wall-budget-still
- **First known not working:** `5b46a8b429` integrate bug-gate-native-dumpfull-part6
- **Seen red in the full gate at:** `90778e0117` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-90778e01.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
