# Gate: stdlib-dylib is red on master

**Job:** `stdlib-dylib`. Filed by the full gate at `74e7e1bd3a`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py stdlib-dylib`), then fix the cause.

## Gate ledger

- **Last known working:** `809dd1c49c` integrate bug-land-codegen-bignum-coercion-site-ga
- **First known not working:** `74e7e1bd3a` integrate bug-codegen-self-call-lowers-to-undefine
- **Seen red in the full gate at:** `74e7e1bd3a` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-74e7e1bd.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-stdlib-dylib.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
