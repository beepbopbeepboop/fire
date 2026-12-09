# Gate: doc-refs is red on master

**Job:** `doc-refs`. Filed by the full gate at `0751f8cb6b`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs`), then fix the cause.

## Gate ledger

- **Last known working:** `f980264208` integrate fix-proof-fix-gate-enum-desugar
- **First known not working:** `1feecbc787` integrate bug-codegen-none-add-maybe-none-slot-sil
- **Seen red in the full gate at:** `0751f8cb6b` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-0751f8cb.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
