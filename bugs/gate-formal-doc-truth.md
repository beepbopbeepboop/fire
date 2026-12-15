# Gate: formal-doc-truth is red on master

**Job:** `formal-doc-truth`. Filed by the full gate at `1c0c4660ce`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-doc-truth`), then fix the cause.

## Gate ledger

- **Last known working:** `e0cc1ca43b` integrate bug-codegen-fstring-c-width-align
- **First known not working:** `27deb359c4` land: a20n458 LAND DONE full (factory pin hello, both docs deleted)
- **Seen red in the full gate at:** `1c0c4660ce` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-1c0c4660.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-doc-truth.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
