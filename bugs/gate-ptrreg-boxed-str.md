# Gate: ptrreg-boxed-str is red on master

**Job:** `ptrreg-boxed-str`. Filed by the full gate at `cf4aa5a367`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py ptrreg-boxed-str`), then fix the cause.

## Gate ledger

- **Last known working:** `219904b914` integrate fix-replan-formal-x86-endtoend-memory-ceiling-over8
- **First known not working:** `71841984ca` Merge branch 'master' of /Users/mrs/net/chatgpt/claude/mojo-reference
- **Seen red in the full gate at:** `cf4aa5a367` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-cf4aa5a3.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-ptrreg-boxed-str.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
