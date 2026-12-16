# Gate: pydiff-ratchet is red on master

**Job:** `pydiff-ratchet`. Filed by the full gate at `e0cc1ca43b`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py pydiff-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `1e321a0003` Merge branch 'master' into integ
- **First known not working:** `060960a3c4` land: a20n427 factory pin green + real-file loci (partial; Done-when sequence in doc)
- **Seen red in the full gate at:** `e0cc1ca43b` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-e0cc1ca4.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-pydiff-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
