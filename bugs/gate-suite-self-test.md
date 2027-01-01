# Gate: suite-self-test is red on master

**Job:** `suite-self-test`. Filed by the full gate at `264098acae`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py suite-self-test`), then fix the cause.

## Gate ledger

- **Last known working:** `afd2aca41a` integrate bug-codegen-loop-over-plain-function-ret-2
- **First known not working:** `210191e85b` integrate fix-gate-bootstrap-stage2-cc-r2
- **Seen red in the full gate at:** `264098acae` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-264098ac.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-suite-self-test.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.

## Status

- 2026-12-31 (measured during the formal-os landing merge, 2c0db060f): a direct
  `python3 test_suite.py` on the merged tree gives **606 passed, 12 failed**.
  The two disabled-census failures (`disabled: the real registry has no job
  that is not run` and `disabled markers: ...`) are registry-vs-census drift
  that pre-exists on master identically: the registry disables `mojoc` and
  `selfhost`, which the census in test_suite.py omits, while the census still
  names `formal-sweep-truth`, `formal-time`, `gimplerunner`,
  `linked-list-link-mode-builds`, `linked-list-reversed`, `nonlocal`,
  `sqliteruntime` and `stdlib-dylib`, all re-enabled on master. The remaining
  ten: budgets residue (2), estate (1), formal doc index (3 — stale block from
  other lanes' doc moves/additions), the unwired
  `test_runner_job_is_registered_to_run` pin (defined, never called by
  main(); identical on master), admission (2 — mojoc's exclusive reservation),
  expect count (1). Each is owned by its own lane; the census sync is part of
  whatever makes this job green. `formal-os` itself is NOT part of the drift:
  the landing merge removed it from the registry marker and from both census
  lists together, and its pin
  (`formal-os: the registration runs`) passes.

- 2026-12-31 (the gate-formal-lean-proof-memory-ceiling ADAPT landing): FIVE
  of the twelve are resolved by this landing. The expect-count item: the
  census and the registry marker had drifted apart — the marker stated
  "3 of 28" while this file's census entry said 6 and the run produced
  7 of 30 — and the landing re-landed the wide_recv + list_literal_index
  records, moved the marker to an honest "1 of 30" and the census entry to 1,
  so the check passes. The three formal-doc-index items: the landing's doc
  operations (two stale peak-record docs deleted as fixed by the landing, one
  arm64 doc filed) required regenerating OPEN_WORK.md's block, and
  `python3 tools/formal_doc_index.py --write` cleared all three — the block is
  current, and it also synced the pre-existing area move of
  `bugs/focus/FORMAL_library_export_remainders.md` (back_edges -> overloads)
  that the stale block predated. Measured after the landing:
  `python3 test_suite.py` gives 611 passed / 8 failed (was 607/12 at the
  measurement above). The remaining eight are unchanged and lane-owned:
  budgets residue (2), disabled census (2), estate (1), the unwired
  `test_runner_job_is_registered_to_run` pin (1), admission (2).

