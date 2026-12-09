# Gate: doc-refs is red on master

**Job:** `doc-refs`. Filed by the full gate at `34f0a6cb84`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs`), then fix the cause.

## Gate ledger

- **Last known working:** `709a2ef119` Merge branch 'master' into integ
- **First known not working:** `f17e9ae71a` integrate bug-codegen-tagged-nested-tuple-slot-rea
- **Seen red in the full gate at:** `34f0a6cb84` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-34f0a6cb.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
