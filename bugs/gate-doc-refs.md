# Gate: doc-refs is red on master

**Job:** `doc-refs`. Filed by the full gate at `01b9aa8e3b`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs`), then fix the cause.

## Gate ledger

- **Last known working:** `c883fd525e` integrate bug-codegen-prelude-sort-is-not-resolved-2
- **First known not working:** `8f5499c6a2` Swarm: the dead-work survey — rescue tasks for dead attempts whose doc is not on master
- **Seen red in the full gate at:** `01b9aa8e3b` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-01b9aa8e.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
