# Gate: type-string-ratchet is red on master

**Job:** `type-string-ratchet`. Filed by the full gate at `cf55c387b7`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py type-string-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `6c7a854115` integrate: regenerate mojo/middle/rt_sigs.py from runtime/*.h
- **First known not working:** `8e2e1d6fb3` integrate bug-codegen-contextlib-inner-async-with
- **Seen red in the full gate at:** `cf55c387b7` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-cf55c387.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-type-string-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
