# Gate: import-relative-signature is red on master

**Job:** `import-relative-signature`. Filed by the full gate at `50a8a80bd4`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py import-relative-signature`), then fix the cause.

## Gate ledger

- **Last known working:** `bb76a6ad50` integrate fix-gate-extend-register-refusal
- **First known not working:** `1bc54ef549` Merge master into gir-fix (worklist: keep both Status sets)
- **Seen red in the full gate at:** `50a8a80bd4` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-50a8a80b.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-import-relative-signature.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
