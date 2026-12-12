# Gate: stdlib-syntax-quick-bench-math is red on master

**Job:** `stdlib-syntax-quick-bench-math`. Filed by the full gate at `bf39133eab`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py stdlib-syntax-quick-bench-math`), then fix the cause.

## Gate ledger

- **Last known working:** `0ad5eb958c` integrate fix-replan-formal-eval-eq-mojo-bridge-red-on-head-p
- **First known not working:** `00750ac4c7` integrate bug-codegen-casesgen-sibling-build-error
- **Seen red in the full gate at:** `bf39133eab` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-bf39133e.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-stdlib-syntax-quick-bench-math.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
