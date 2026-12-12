# Gate: doc-refs is red on master

**Job:** `doc-refs`. Filed by the full gate at `02ba526ceb`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs`), then fix the cause.

## Gate ledger

- **Last known working:** `3b16dc0320` integrate bug-land-mid-codegen-cross-arch-dylib-ge-2
- **First known not working:** `01623422e6` integrate bug-formal-elf-runtime-not-built-part4-p-8
- **Seen red in the full gate at:** `02ba526ceb` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-02ba526c.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
