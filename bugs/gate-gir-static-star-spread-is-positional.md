# Gate: gir-static-star-spread-is-positional is red on master

**Job:** `gir-static-star-spread-is-positional`. Filed by the full gate at `614de0a2a2`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py gir-static-star-spread-is-positional`), then fix the cause.

## Gate ledger

- **Last known working:** `1d91adda92` integrate fix-proof-fix-gate-gimplerunner
- **First known not working:** `614de0a2a2` integrate fix-proof-bug-land-mid-gate-type-string-ratchet
- **Seen red in the full gate at:** `614de0a2a2` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-614de0a2.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-gir-static-star-spread-is-positional.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
