# Gate: int64-native-arith is red on master

**Job:** `int64-native-arith`. Filed by the full gate at `cf55c387b7`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py int64-native-arith`), then fix the cause.

## Gate ledger

- **Last known working:** `6c7a854115` integrate: regenerate mojo/middle/rt_sigs.py from runtime/*.h
- **First known not working:** `4e634dc7cd` integrate bug-codegen-subscript-static-kinds-stale
- **Seen red in the full gate at:** `cf55c387b7` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-cf55c387.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-int64-native-arith.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
