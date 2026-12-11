# Gate: arms-extracted is red on master

**Job:** `arms-extracted`. Filed by the full gate at `12ce879b62`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py arms-extracted`), then fix the cause.

## Gate ledger

- **Last known working:** `2361498605` integrate bug-formal-elf-runtime-not-built-part4-p-2
- **First known not working:** `94d0198fad` integrate bug-codegen-struct-union-plus-none-local
- **Seen red in the full gate at:** `12ce879b62` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-12ce879b.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-arms-extracted.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
