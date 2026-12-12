# Gate: cli-usage-text is red on master

**Job:** `cli-usage-text`. Filed by the full gate at `ef3cbf6038`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py cli-usage-text`), then fix the cause.

## Gate ledger

- **Last known working:** `c0ecc56af0` integrate bug-land-fix-rescue-orchestration-kills
- **First known not working:** `da39a22f73` Merge branch 'gir-perf2'
- **Seen red in the full gate at:** `ef3cbf6038` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-ef3cbf60.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-cli-usage-text.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
