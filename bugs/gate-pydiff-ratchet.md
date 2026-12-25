# Gate: pydiff-ratchet is red on master

**Job:** `pydiff-ratchet`. Filed by the full gate at `8c30b0f9d2`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py pydiff-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `849d93ff26` integrate bug-mid-codegen-dict-subclass-repr-is-ob
- **First known not working:** `8c30b0f9d2` integrate bug-mid-codegen-float-results-of-a-key-2
- **Seen red in the full gate at:** `8c30b0f9d2` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-8c30b0f9.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-pydiff-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
