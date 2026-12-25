# Gate: formal-lean-proof-memory-ceiling is red on master

**Job:** `formal-lean-proof-memory-ceiling`. Filed by the full gate at `a56dd04ebc`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-lean-proof-memory-ceiling`), then fix the cause.

## Gate ledger

- **Last known working:** none recorded (no earlier full-gate run covered this job)
- **First known not working:** not bisected: the run at 7cdd4690ab did not report this job green (it did not run there), so there is no last_good to bisect from
- **Seen red in the full gate at:** `3501ca8f9b` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-3501ca8f.log`)
- **No marker:** the ledger wrote no `disabled=` argument naming this doc for `formal-lean-proof-memory-ceiling` (its registration already carries an `expect=`/`disabled=` marker somebody wrote, which the ledger does not overwrite), so there is no switch to remove: the gate RUNS this job and it fails. Fix the cause (if that existing marker is the switch, it is what has to change), make the job pass, and delete this doc in the same commit.
