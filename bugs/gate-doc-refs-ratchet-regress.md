# Gate: doc-refs-ratchet-regress is red on master

**Job:** `doc-refs-ratchet-regress`. Filed by the full gate at `c9bcb9cb40`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py doc-refs-ratchet-regress`), then fix the cause.

## Gate ledger

- **Last known working:** `d688f4bd33` integrate bug-land-gir-selfhost-worklist-part9-par
- **First known not working:** `8d83cab2cd` integrate fix-rescue-bootstrap-stage2-dumps-fire-main-py
- **Seen red in the full gate at:** `c9bcb9cb40` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-c9bcb9cb.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-doc-refs-ratchet-regress.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.

## Status

- 2026-12-12, measured on master `1ed69e2dc` by the LAND lane for
  `LAND-fix-replan-formal-eval-eq-mojo` (which adds one pin to the same
  file): the file has 29 pins and 4 of them fail here — this job's red:
  - `test_ratchet_regress_file_is_registered_in_check` — `doc-refs-ratchet-regress`
    is switched off by this doc's `disabled=` marker;
  - `test_gate_doc_refs_02ba526c_gains_are_retargeted` and
    `test_gate_doc_refs_1742f2d0_gains_are_retargeted` — both assert that same
    marker is absent;
  - `test_gate_doc_refs_2026_12_11_gains_are_retargeted` — `FileNotFoundError`
    on the sibling `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2.md`
    (the pin still reads that doc's old `mid/` path; master moved it to
    `hard/` in `2db751c57`).

  So the fix this doc names has two parts: drop the `disabled=` marker and
  make the file green, retargeting that one `mid/` path to `hard/`. The other
  25 pins, including the 2026-12-12 bigbody-measurement consolidation pin,
  pass on `1ed69e2dc`.
