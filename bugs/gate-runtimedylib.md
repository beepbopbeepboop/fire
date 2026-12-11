# Gate: runtimedylib is red on master

**Job:** `runtimedylib`. Filed by the full gate at `522eb2eed7`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py runtimedylib`), then fix the cause.

## Gate ledger

- **Last known working:** `fcfec1796d` integrate bug-gir-selfhost-worklist-part2-part2-2
- **First known not working:** `6ee5e28723` integrate bug-land-formal-core-hostmods-three-grou
- **Seen red in the full gate at:** `522eb2eed7` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-522eb2ee.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-runtimedylib.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
