SPLIT: gate-linked-list-copycounter-element-part1, gate-linked-list-copycounter-element-part3 (imported in-tree half verified green on master; see test_linked_list_copycounter_element.py imported)

# Gate: linked-list-copycounter-element is red on master

**Job:** `linked-list-copycounter-element`. Filed by the full gate at `e6fe6d42c8`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py linked-list-copycounter-element`), then fix the cause.

## Gate ledger

- **Last known working:** `d34887ebe0` Merge branch 'master' into integ
- **First known not working:** `da6d18b85d` integrate bug-codegen-local-class-import-collision
- **Seen red in the full gate at:** `e6fe6d42c8` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-e6fe6d42.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/hard/gate-linked-list-copycounter-element.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
