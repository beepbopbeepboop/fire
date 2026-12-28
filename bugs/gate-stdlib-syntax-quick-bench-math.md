# Gate: stdlib-syntax-quick-bench-math is red on master

**Job:** `stdlib-syntax-quick-bench-math`. Filed by the full gate at `d07b855c89`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py stdlib-syntax-quick-bench-math`), then fix the cause.

## Gate ledger

- **Last known working:** `40d66d70d5` integrate bug-codegen-stdlib-module-name-as-value
- **First known not working:** `d07b855c89` integrate bug-mid-codegen-selfhost-workarounds-hid-2
- **Seen red in the full gate at:** `d07b855c89` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-d07b855c.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-stdlib-syntax-quick-bench-math.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
