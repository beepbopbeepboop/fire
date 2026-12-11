# Gate: type-string-ratchet is red on master

**Job:** `type-string-ratchet`. Filed by the full gate at `794e379893`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py type-string-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `688759c0fc` integrate fix-replan-formal-x86-endtoend-memory-ceiling-over8
- **First known not working:** `794e379893` integrate bug-codegen-os-path-join-word-attribute
- **Seen red in the full gate at:** `794e379893` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-794e3798.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-type-string-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
