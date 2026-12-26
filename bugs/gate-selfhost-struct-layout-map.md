# Gate: selfhost-struct-layout-map is red on master

**Job:** `selfhost-struct-layout-map`. Filed by the full gate at `cdfdc8a30d`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py selfhost-struct-layout-map`), then fix the cause.

## Gate ledger

- **Last known working:** `03d305380d` integrate bug-land-formal-a-structs-method-is-not-14
- **First known not working:** `615fc94002` Merge branch 'master' into work/boot-check
- **Seen red in the full gate at:** `cdfdc8a30d` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-cdfdc8a3.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-selfhost-struct-layout-map.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
