# Gate: pydiff-ratchet is red on master

**Job:** `pydiff-ratchet`. Filed by the full gate at `5002f7028a`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py pydiff-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `c883fd525e` integrate bug-codegen-prelude-sort-is-not-resolved-2
- **First known not working:** `3791842a5a` Merge remote-tracking branch 'fire240/master'
- **Seen red in the full gate at:** `5002f7028a` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-5002f702.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-pydiff-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
