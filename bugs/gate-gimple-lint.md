# Gate: gimple-lint is red on master

**Job:** `gimple-lint`. Created when branch `master` (task `master`) turned the gate red.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

It is red on `master`: reproduce it there (`python3 tools/suite.py gimple-lint`), then fix the cause. Do not skip or mark the test.

## Gate ledger

- **Last known working:** `45b9e40837` Merge branch 'master' into integ
- **First known not working:** `24a280b9bf` codegen: ord, chr, len, float, bool, list and repr work as function values (word-ABI wrappers)
- **Seen red in the full gate at:** `8a464514b8` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-8a464514.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-gimple-lint.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
