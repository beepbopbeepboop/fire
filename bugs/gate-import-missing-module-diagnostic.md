# Gate: import-missing-module-diagnostic is red on master

**Job:** `import-missing-module-diagnostic`. Filed by the full gate at `3f58411834`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py import-missing-module-diagnostic`), then fix the cause.

## Gate ledger

- **Last known working:** `73c93b4ca5` integrate bug-codegen-file-flush-missing
- **First known not working:** `3f58411834` integrate bug-suite-dangling-walk-line-wraps-in-md
- **Seen red in the full gate at:** `3f58411834` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-3f584118.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-import-missing-module-diagnostic.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
