# Gate: pydiff-ratchet is red on master

**Job:** `pydiff-ratchet`. Filed by the full gate at `3e0e16d0ce`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py pydiff-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `4bb6236f14` integrate: regenerate mojo/middle/rt_sigs.py from runtime/*.h
- **First known not working:** `c8a0237bfe` codegen: a number that equals a class type tag prints as a number
- **Seen red in the full gate at:** `3e0e16d0ce` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-3e0e16d0.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-pydiff-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
