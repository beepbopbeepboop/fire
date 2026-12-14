# Gate: gimple is red on master

**Job:** `gimple`. Filed by the full gate at `bb76a6ad50`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py gimple`), then fix the cause.

## Gate ledger

- **Last known working:** `b11f1eed69` Merge branch 'master' into integ
- **First known not working:** `443d521366` land: a20n237 selfhost emit_nvidia second-sibling base-stmts join fix (partial, locus 1 gone)
- **Seen red in the full gate at:** `bb76a6ad50` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-bb76a6ad.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-gimple.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
