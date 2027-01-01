SPLIT: gate-selfhost-part1, gate-selfhost-part2
# Gate: selfhost is red on master

**Job:** `selfhost`. Filed by the full gate at `28731ef79e`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py selfhost`), then fix the cause.

## Gate ledger

- **Last known working:** `4d27a991d5` integrate bug-land-mid-codegen-dict-pop-no-default-5
- **First known not working:** `319081ae0e` Merge branch 'work/f-list' into work/merge
- **Seen red in the full gate at:** `28731ef79e` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-28731ef7.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/hard/gate-selfhost.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
