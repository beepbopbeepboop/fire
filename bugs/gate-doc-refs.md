# Gate: doc-refs is red on master

**Job:** `doc-refs`. Filed by the full gate at `9e883e8302`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs`), then fix the cause.

## Gate ledger

- **Last known working:** `d58dd034bf` integrate bug-test-analyzer-build-timeout-counts-m
- **First known not working:** `9786d724a0` integrate bug-land-fix-rescue-compile-fail-tools-c
- **Seen red in the full gate at:** `9e883e8302` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-9e883e83.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
