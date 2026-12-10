# Gate: type-string-ratchet is red on master

**Job:** `type-string-ratchet`. Filed by the full gate at `74e7e1bd3a`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py type-string-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `809dd1c49c` integrate bug-land-codegen-bignum-coercion-site-ga
- **First known not working:** `969bdab8cb` integrate bug-codegen-plugin-hook-comptime-if-not-2
- **Seen red in the full gate at:** `74e7e1bd3a` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-74e7e1bd.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-type-string-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
