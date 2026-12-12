# Gate: type-string-ratchet is red on master

**Job:** `type-string-ratchet`. Filed by the full gate at `6ecdfabe92`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py type-string-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `0ad5eb958c` integrate fix-replan-formal-eval-eq-mojo-bridge-red-on-head-p
- **First known not working:** `00750ac4c7` integrate bug-codegen-casesgen-sibling-build-error
- **Seen red in the full gate at:** `6ecdfabe92` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-6ecdfabe.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-type-string-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
