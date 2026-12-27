# Gate: dict-get-no-args is red on master

**Job:** `dict-get-no-args`. Filed by the full gate at `07783a584f`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py dict-get-no-args`), then fix the cause.

## Gate ledger

- **Last known working:** `d14e4c90cc` integrate bug-land-tstring-what-differs-from-the-l-2
- **First known not working:** `f199761ce2` codegen: a word left of `in <str>` is the string; class attributes through an untyped instance
- **Seen red in the full gate at:** `07783a584f` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-07783a58.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-dict-get-no-args.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
