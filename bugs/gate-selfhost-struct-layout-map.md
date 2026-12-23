# Gate: selfhost-struct-layout-map is red on master

**Job:** `selfhost-struct-layout-map`. Filed by the full gate at `d34887ebe0`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py selfhost-struct-layout-map`), then fix the cause.

## Gate ledger

- **Last known working:** `83133fdc10` integrate bug-mid-codegen-method-unexpected-keywor
- **First known not working:** `d52e3e5f7e` integrate fix-gate-async-void-return
- **Seen red in the full gate at:** `d34887ebe0` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-d34887eb.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-selfhost-struct-layout-map.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
