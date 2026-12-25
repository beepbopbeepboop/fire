# Gate: gimple-lint is red on master

**Job:** `gimple-lint`. Created when branch `master` (task `master`) turned the gate red.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

It is red on `master`: reproduce it there (`python3 tools/suite.py gimple-lint`), then fix the cause. Do not skip or mark the test.

## Gate ledger

- **Last known working:** `849d93ff26` integrate bug-mid-codegen-dict-subclass-repr-is-ob
- **First known not working:** `3756661a48` codegen: tighten mixed spread check and pointer copy casts
- **Seen red in the full gate at:** `8c30b0f9d2` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-8c30b0f9.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-gimple-lint.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
