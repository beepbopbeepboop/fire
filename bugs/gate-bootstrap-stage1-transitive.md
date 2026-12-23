# Gate: bootstrap-stage1-transitive is red on master

**Job:** `bootstrap-stage1-transitive`. Filed by the full gate at `50a8a80bd4`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py bootstrap-stage1-transitive`), then fix the cause.

## Gate ledger

- **Last known working:** `b11f1eed69` Merge branch 'master' into integ
- **First known not working:** `5aaf68fbb0` land: a20n236 dict spread into nested closure binds by name, doc deleted (full)
- **Seen red in the full gate at:** `50a8a80bd4` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-50a8a80b.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-bootstrap-stage1-transitive.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
