# Gate: type-string-ratchet is red on master

**Job:** `type-string-ratchet`. Filed by the full gate at `870a73a1d1`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py type-string-ratchet`), then fix the cause.

## Done when

    python3 tools/memslot.py --gb 8 --label type-ratchet -- python3 test_type_string_ratchet.py

exits 0 (0 failures) with the type-string patterns at baseline (0/0/0).

## Gate ledger

- **Last known working:** `b4c2a5d62a` integrate bug-land-fix-rescue-formal-os
- **First known not working:** `2e27b6df21` integrate bug-land-mid-gate-bootstrap-stage2-cc-pa
- **Seen red in the full gate at:** `870a73a1d1` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-870a73a1.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-type-string-ratchet.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
