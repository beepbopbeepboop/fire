# Gate: scalar-conv-frees-fresh-operand is red on master

**Job:** `scalar-conv-frees-fresh-operand`. Filed by the full gate at `8a464514b8`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py scalar-conv-frees-fresh-operand`), then fix the cause.

## Gate ledger

- **Last known working:** `45b9e40837` Merge branch 'master' into integ
- **First known not working:** `24a280b9bf` codegen: ord, chr, len, float, bool, list and repr work as function values (word-ABI wrappers)
- **Seen red in the full gate at:** `8a464514b8` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-8a464514.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-scalar-conv-frees-fresh-operand.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
