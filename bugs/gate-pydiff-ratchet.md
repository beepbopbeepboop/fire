# Gate: pydiff-ratchet is red on master

**Job:** `pydiff-ratchet`. Filed by the full gate at `48d0d3e7ed`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py pydiff-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `219904b914` integrate fix-replan-formal-x86-endtoend-memory-ceiling-over8
- **First known not working:** `b26eb7153f` CODEGEN_linked_list: link-mode iteration for x in l works for all element types
- **Seen red in the full gate at:** `48d0d3e7ed` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-48d0d3e7.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-pydiff-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
