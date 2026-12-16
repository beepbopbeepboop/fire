# Gate: globcompiled is red on master

**Job:** `globcompiled`. Filed by the full gate at `bec8246dbd`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py globcompiled`), then fix the cause.

## Gate ledger

- **Last known working:** `1c0c4660ce` integrate bug-land-codegen-except-as-handler-body
- **First known not working:** `f6373a6080` integrate bug-land-codegen-is-none-integer-zero-wo
- **Seen red in the full gate at:** `bec8246dbd` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-bec8246d.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-globcompiled.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
