# Gate: doc-refs is red on master

**Job:** `doc-refs`. Filed by the full gate at `78332f15ea`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs`), then fix the cause.

## Gate ledger

- **Last known working:** `a919d90d6d` integrate fix-rescue-orchestration-kills-log-refused-flood
- **First known not working:** `66987893e7` integrate bug-land-fix-rescue-suite-gimplegenerato
- **Seen red in the full gate at:** `78332f15ea` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-78332f15.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
