# Gate: doc-refs-stale-verdicts is red on master

**Job:** `doc-refs-stale-verdicts`. Filed by the full gate at `5a8f361a6d`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs-stale-verdicts`), then fix the cause.

## Gate ledger

- **Last known working:** `74e7e1bd3a` integrate bug-codegen-self-call-lowers-to-undefine
- **First known not working:** `7e42f30928` Merge branch 'master' of /Users/mrs/net/chatgpt/claude/mojo-reference2/../mojo-reference
- **Seen red in the full gate at:** `5a8f361a6d` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-5a8f361a.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs-stale-verdicts.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
