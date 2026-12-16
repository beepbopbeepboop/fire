# Gate: doc-refs is red on master

**Job:** `doc-refs`. Filed by the full gate at `fef347c336`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs`), then fix the cause.

## Gate ledger

- **Last known working:** `21b8095e35` integrate bug-codegen-enumerate-siter-bytes-start
- **First known not working:** `fef347c336` integrate bug-codegen-enumerate-wrapper-for-over-v
- **Seen red in the full gate at:** `fef347c336` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-fef347c3.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
