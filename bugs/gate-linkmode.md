# Gate: linkmode is red on master

**Job:** `linkmode`. Filed by the full gate at `14306aa866`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py linkmode`), then fix the cause.

## Gate ledger

- **Last known working:** `bb76a6ad50` integrate fix-gate-extend-register-refusal
- **First known not working:** `1bc54ef549` Merge master into gir-fix (worklist: keep both Status sets)
- **Seen red in the full gate at:** `14306aa866` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-14306aa8.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-linkmode.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
