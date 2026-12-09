# Gate: pydiff-ratchet is red on master

**Job:** `pydiff-ratchet`. Filed by the full gate at `e6d59731fd`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py pydiff-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `0751f8cb6b` integrate bug-runtime-list-extend-desyncs-kinds-ro
- **First known not working:** `03820e338b` integrate bug-codegen-rowless-all-int-list-generic
- **Seen red in the full gate at:** `e6d59731fd` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-e6d59731.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-pydiff-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
