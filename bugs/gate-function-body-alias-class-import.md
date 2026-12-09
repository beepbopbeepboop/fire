# Gate: function-body-alias-class-import is red on master

**Job:** `function-body-alias-class-import`. Filed by the full gate at `b4d917bd64`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py function-body-alias-class-import`), then fix the cause.

## Gate ledger

- **Last known working:** `5002f7028a` integrate bug-land-fix-rescue-compile-fail-tools-g
- **First known not working:** `6c10098e49` integrate bug-land-codegen-contextlib-exit-wrapper
- **Seen red in the full gate at:** `b4d917bd64` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-b4d917bd.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-function-body-alias-class-import.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
