# Gate: pydiff-ratchet is red on master

**Job:** `pydiff-ratchet`. Filed by the full gate at `e14037b1ad`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py pydiff-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `3f58411834` integrate bug-suite-dangling-walk-line-wraps-in-md
- **First known not working:** `89936dfcc0` integrate bug-codegen-tuple-slot-is-none-nested
- **Seen red in the full gate at:** `e14037b1ad` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-e14037b1.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-pydiff-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
