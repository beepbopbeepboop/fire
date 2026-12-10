# Gate: extend-register-refusal is red on master

**Job:** `extend-register-refusal`. Filed by the full gate at `c57b6813a0`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py extend-register-refusal`), then fix the cause.

## Gate ledger

- **Last known working:** `6dbfea49f4` integrate bug-codegen-lambda-param-type-from-callb
- **First known not working:** `e75722029b` Merge branch 'master' into gir-perf2
- **Seen red in the full gate at:** `c57b6813a0` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-c57b6813.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-extend-register-refusal.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
