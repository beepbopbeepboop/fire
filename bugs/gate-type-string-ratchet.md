# Gate: type-string-ratchet is red on master

**Job:** `type-string-ratchet`. Filed by the full gate at `6dbfea49f4`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py type-string-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `78332f15ea` integrate bug-formal-arm64-instruction-coverage-pa-4
- **First known not working:** `e3d1810bf9` integrate bug-land-codegen-linked-list-reflection
- **Seen red in the full gate at:** `6dbfea49f4` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-6dbfea49.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-type-string-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
