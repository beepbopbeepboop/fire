# Gate: rthdrscan is red on master

**Job:** `rthdrscan`. Filed by the full gate at `688759c0fc`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py rthdrscan`), then fix the cause.

## Gate ledger

- **Last known working:** `6239255672` integrate bug-land-type-string-ratchet-2-2
- **First known not working:** `9f94e7ad95` integrate bug-codegen-keyerror-args-carry-quoted-t
- **Seen red in the full gate at:** `688759c0fc` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-688759c0.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-rthdrscan.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
