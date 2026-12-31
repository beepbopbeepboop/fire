# Gate: sqliteruntime is red on master

**Job:** `sqliteruntime`. Filed by the full gate at `6c7a854115`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py sqliteruntime`), then fix the cause.

## Gate ledger

- **Last known working:** `c883fd525e` integrate bug-codegen-prelude-sort-is-not-resolved-2
- **First known not working:** not bisected: job did not run at cd4a8f8d54; cannot bisect
- **Seen red in the full gate at:** `6c7a854115` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-6c7a8541.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-sqliteruntime.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.

## Done when

`python3 test_sqlite3_runtime.py` passes, including the new
`test_fixtures_are_the_gimple_runtime_programs` regression and the
build/link/run checks over both pipelines. The job's registration then drops
`disabled=`, and this doc is deleted in the same commit.
