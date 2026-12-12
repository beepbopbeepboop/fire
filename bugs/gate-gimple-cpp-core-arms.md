# Gate: gimple-cpp-core-arms is red on master

**Job:** `gimple-cpp-core-arms`. Filed by the full gate at `c9bcb9cb40`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py gimple-cpp-core-arms`), then fix the cause.

## Gate ledger

- **Last known working:** `74e5c2508e` integrate fix-proof-bug-gate-fp16-param-x86-64-test-in-no-bu
- **First known not working:** `ed87ab9ba1` CODEGEN stdlib closure: dynamic re in C++ generators, match attrs, VERBOSE
- **Seen red in the full gate at:** `c9bcb9cb40` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-c9bcb9cb.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-gimple-cpp-core-arms.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
