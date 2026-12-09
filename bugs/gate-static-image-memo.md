# Gate: static-image-memo is red on master

**Job:** `static-image-memo`. Filed by the full gate at `01b9aa8e3b`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py static-image-memo`), then fix the cause.

## Gate ledger

- **Last known working:** `cf55c387b7` Merge branch 'master' into integ
- **First known not working:** `0044e557bf` integrate bug-codegen-boxed-mut-local-try-raise-ad
- **Seen red in the full gate at:** `01b9aa8e3b` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-01b9aa8e.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-static-image-memo.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
