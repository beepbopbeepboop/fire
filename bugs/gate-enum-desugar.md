# Gate: enum-desugar is red on master

**Job:** `enum-desugar`. Filed by the full gate at `288caa85c6`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py enum-desugar`), then fix the cause.

## Gate ledger

- **Last known working:** `e2d0904467` integrate fix-rescue-gate-check-silentnoop-lean-timeout-3
- **First known not working:** `1df6f278f7` S4/S5/S6 type-solver adoption switches default ON (FIRE_TSOLVE_<X>=0 is off); compile key names the off switches; tests use explicit 0 for off
- **Seen red in the full gate at:** `288caa85c6` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-288caa85.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-enum-desugar.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
