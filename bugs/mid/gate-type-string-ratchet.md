# Gate: type-string-ratchet is red on master

**Job:** `type-string-ratchet`. Filed by the full gate at `28731ef79e`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py type-string-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `01939fab47` integrate fix-proof-bug-codegen-frozendict-fromkeys-segfault
- **First known not working:** `766699a747` Merge branch 'work/a-refuse' into work/boot-check
- **Seen red in the full gate at:** `28731ef79e` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-28731ef7.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/mid/gate-type-string-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
