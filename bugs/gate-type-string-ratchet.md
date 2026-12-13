# Gate: type-string-ratchet is red on master

**Job:** `type-string-ratchet`. Filed by the full gate at `264098acae`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py type-string-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `cf4aa5a367` integrate bug-land-fix-rescue-formal-eval-eq-mojo
- **First known not working:** `00775d970c` rustbench: lenient inlinable list read for loop-internal element loads
- **Seen red in the full gate at:** `264098acae` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-264098ac.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-type-string-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
