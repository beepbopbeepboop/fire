# Gate: doc-refs-ratchet-regress is red on master

**Job:** `doc-refs-ratchet-regress`. Filed by the full gate at `0ad5eb958c`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs-ratchet-regress`), then fix the cause.

## Gate ledger

- **Last known working:** none recorded (no earlier full-gate run covered this job)
- **First known not working:** not bisected: the run at fb6edb7425 did not report this job green (it did not run there), so there is no last_good to bisect from
- **Seen red in the full gate at:** `0ad5eb958c` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-0ad5eb95.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs-ratchet-regress.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
