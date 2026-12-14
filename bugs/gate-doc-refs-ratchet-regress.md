# Gate: doc-refs-ratchet-regress is red on master

**Job:** `doc-refs-ratchet-regress`. Filed by the full gate at `b11f1eed69`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs-ratchet-regress`), then fix the cause.

## Gate ledger

- **Last known working:** `52c275088e` integrate bug-land-fix-rescue-land-gate-native-dum
- **First known not working:** `c7fd5a36ac` Merge branch 'master' of /Users/mrs/net/chatgpt/claude/mojo-reference
- **Seen red in the full gate at:** `b11f1eed69` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-b11f1eed.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs-ratchet-regress.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
