# Gate: formal-doc-truth is red on master

**Job:** `formal-doc-truth`. Filed by the full gate at `6c7a854115`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-doc-truth`), then fix the cause.

## Gate ledger

- **Last known working:** `c883fd525e` integrate bug-codegen-prelude-sort-is-not-resolved-2
- **First known not working:** `6f6217521f` Merge branch 'master' of /Users/mrs/net/chatgpt/claude/mojo-reference2/../mojo-reference
- **Seen red in the full gate at:** `6c7a854115` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-6c7a8541.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-formal-doc-truth.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
