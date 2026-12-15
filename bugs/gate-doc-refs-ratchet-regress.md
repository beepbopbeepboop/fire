# Gate: doc-refs-ratchet-regress is red on master

**Job:** `doc-refs-ratchet-regress`. Filed by the full gate at `14306aa866`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs-ratchet-regress`), then fix the cause.

## Gate ledger

- **Last known working:** `50a8a80bd4` integrate bug-land-fix-rescue-gate-check-silentnoo
- **First known not working:** `1863d60317` bugs reorg: bugs/x86 (ELF-linux/CUDA/x86-ceiling gated families, 32) + bugs/focus (closable queue, 51) — march focus to zero
- **Seen red in the full gate at:** `14306aa866` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-14306aa8.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs-ratchet-regress.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
