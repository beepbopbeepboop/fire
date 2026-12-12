# Gate: arms-extracted is red on master

**Job:** `arms-extracted`. Filed by the full gate at `c9bcb9cb40`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py arms-extracted`), then fix the cause.

## Gate ledger

- **Last known working:** `74e5c2508e` integrate fix-proof-bug-gate-fp16-param-x86-64-test-in-no-bu
- **First known not working:** `5750af75ca` integrate bug-codegen-len-type-on-runtime-kinded-w-2
- **Seen red in the full gate at:** `c9bcb9cb40` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-c9bcb9cb.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-arms-extracted.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
