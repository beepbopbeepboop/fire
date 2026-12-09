# Gate: module-globals-compiled is red on master

**Job:** `module-globals-compiled`. Filed by the full gate at `cf55c387b7`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py module-globals-compiled`), then fix the cause.

## Gate ledger

- **Last known working:** `6c7a854115` integrate: regenerate mojo/middle/rt_sigs.py from runtime/*.h
- **First known not working:** `4278b1105f` integrate bug-codegen-dict-iteration-yields-key-te-2
- **Seen red in the full gate at:** `cf55c387b7` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-cf55c387.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-module-globals-compiled.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
