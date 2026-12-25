# Gate: exec-budget-check is red on master

**Job:** `exec-budget-check`. Filed by the full gate at `7cdd4690ab`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py exec-budget-check`), then fix the cause.

## Gate ledger

- **Last known working:** `a24c772126` integrate: regenerate mojo/middle/rt_sigs.py from runtime/*.h
- **First known not working:** `314db58132` Clear test_suite self-test ratchets: sync disabled census, bank budgets residue, excuse estate orphans, re-enable dylib-generic-instances
- **Seen red in the full gate at:** `7cdd4690ab` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-7cdd4690.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-exec-budget-check.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
