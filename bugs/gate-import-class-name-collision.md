# Gate: import-class-name-collision is red on master

**Job:** `import-class-name-collision`. Filed by the full gate at `45b9e40837`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py import-class-name-collision`), then fix the cause.

## Gate ledger

- **Last known working:** `cf0f6f0db3` integrate bug-mid-codegen-varargs-bool-var-prints
- **First known not working:** `45b9e40837` Merge branch 'master' into integ
- **Seen red in the full gate at:** `45b9e40837` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-45b9e408.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-import-class-name-collision.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
