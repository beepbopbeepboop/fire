# Gate: doc-refs is red on master

**Job:** `doc-refs`. Filed by the full gate at `71dc8531f1`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs`), then fix the cause.

## Gate ledger

- **Last known working:** `c421b6cc72` integrate fix-proof-bug-land-gate-function-body-alias-class
- **First known not working:** `13b5cf73a9` integrate bug-formal-svc-step-result-binder-pin-st-2
- **Seen red in the full gate at:** `71dc8531f1` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-71dc8531.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
