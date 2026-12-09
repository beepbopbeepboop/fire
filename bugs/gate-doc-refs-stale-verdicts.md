# Gate: doc-refs-stale-verdicts is red on master

**Job:** `doc-refs-stale-verdicts`. Filed by the full gate at `d58dd034bf`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs-stale-verdicts`), then fix the cause.

## Gate ledger

- **Last known working:** `8639e5441f` integrate bug-gpu-offload-validation-nvidia-part1
- **First known not working:** `f26e815e52` bugs: LAND-codegen-bignum-coercion-site-gaps
- **Seen red in the full gate at:** `d58dd034bf` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-d58dd034.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs-stale-verdicts.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
