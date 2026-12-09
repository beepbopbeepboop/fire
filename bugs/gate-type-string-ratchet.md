# Gate: type-string-ratchet is red on master

**Job:** `type-string-ratchet`. Filed by the full gate at `8639e5441f`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py type-string-ratchet`), then fix the cause.

## Gate ledger

- **Last known working:** `71dc8531f1` integrate bug-codegen-bool-word-type-name-depends
- **First known not working:** `fa6e389e50` integrate bug-gpu-offload-validation-nvidia-part4
- **Seen red in the full gate at:** `8639e5441f` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-8639e544.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-type-string-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
