# Gate: type-string-ratchet is red on master

**Job:** `type-string-ratchet`. Filed by the full gate at `dfc14643fb`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py type-string-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `a2c9d037d7` integrate fix-gate-doc-refs
- **First known not working:** `5a351afe2e` Merge branch 'master' into integ
- **Seen red in the full gate at:** `dfc14643fb` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-dfc14643.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-type-string-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
