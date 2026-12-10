# Gate: stdlib-syntax is red on master

**Job:** `stdlib-syntax`. Created when branch `work/bug-codegen-prelude-sort-is-not-resolved-4` (task `bug-codegen-prelude-sort-is-not-resolved-4`) turned the gate red.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

It is red on `work/bug-codegen-prelude-sort-is-not-resolved-4`: reproduce it there (`python3 tools/suite.py stdlib-syntax`), then fix the cause. Do not skip or mark the test.

Failing files at the time:
- `std/memory/pointer.mojo`

## Gate ledger

- **Last known working:** `809dd1c49c` integrate bug-land-codegen-bignum-coercion-site-ga
- **First known not working:** not bisected: job did not run at 969bdab8cb; cannot bisect
- **Seen red in the full gate at:** `74e7e1bd3a` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-74e7e1bd.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-stdlib-syntax.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
