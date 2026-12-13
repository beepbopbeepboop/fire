# FORMAL x86 endtoend memory ceiling: apply the wide_expr ceiling decision from the fresh record

Part 1 of `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part1.md`
(see its SPLIT line). The hard doc's fit-branch work, rescoped to the one existing test that
already pins both branches. It depends on the measurement filed in
`bugs/mid/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1-part1.md`, which
produces the fresh `wide_expr` record this part reads. That measurement is NOT repeated here.

## Goal

Once `formal/proof_memory_peaks.json` carries a fresh `wide_expr` record (its `text_sha256`
matches the current emitter) whose peak FITS (`formal.lean.proof_ceiling_mb(peak)` is not
`None`, i.e. peak <= 6554 MB at `CEILING_MARGIN = 1.25`, `CEILING_MAX_MB = 8192`), enter
`wide_expr` in `PROOF_MEMORY_MB` at exactly that ceiling, and correct the comment that says
only `wide_recv` fits.

No new test is needed. The hard doc asked for `test_wide_expr_is_in_proof_memory_table`, but
`test_formal_lean_proof_memory_ceiling.py::TestMemoryCeilingTableMatchesRecord::test_wide_expr_ceiling_matches_policy`
already exists and is branch-complete (filed-and-checked by the part-3 work). It asserts, in
order: the record exists, `_check_record_fresh` passes, then either the stem is absent from
the table and `proof_memory_mb` falls back to `LEAN_MEMORY_MB` (gap), or
`PROOF_MEMORY_MB.get("wide_expr")` equals the derived ceiling AND `proof_memory_mb("wide_expr.lean")`
agrees (fit). Adding a second test would duplicate it.

## Acceptance

- Precondition, checked first: `test_wide_expr_ceiling_matches_policy` is green, or red only
  at `_check_record_fresh`. Red at `_check_record_fresh` means the measurement doc above has
  not landed: stop and finish `CONTROL-STATUS: PARTIAL`. Red anywhere else is a different
  failure: stop and report it. Do NOT hand-edit `formal/proof_memory_peaks.json`, and do NOT
  start the measurement (it is about 2 hours at 8 GB and runs under the memslot wrapper alone).
- Fit branch (`proof_ceiling_mb(peak)` is not `None`):
  - `formal/lean.py`: add `"wide_expr": <proof_ceiling_mb(peak)>` to `PROOF_MEMORY_MB`
    (the dict is at `formal/lean.py:386-389`, currently only `wide_recv: 8192`). The value is
    `proof_ceiling_mb(peak)` computed from the fresh record, not a hand-picked number.
  - Update the comment at `formal/lean.py:381-385`. It says the table holds only the stems
    whose clean records fit and that `wide_expr` exceeds the ceiling; after this change that
    claim is false for `wide_expr`. Rewrite it to match the table.
  - `CEILING_MAX_MB` is not raised. `tools/suite.py` is not touched (the `formal-x86-endtoend`
    `expect=` count is a later part, after a corpus run).
- Gap branch (`proof_ceiling_mb(peak)` is `None`): make no `formal/lean.py` change. Record in
  this doc's Status the fresh peak, `peak - 6554` MB and the % still needed. The test above is
  already green in this branch once the record is fresh; it is green, not vacuous, because it
  asserts absence.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py::TestMemoryCeilingTableMatchesRecord::test_wide_expr_ceiling_matches_policy`
(pure Python; it regenerates the `wide_expr` text through `measure_proof_peaks._generate`,
which uses clang for the emit, and runs NO Lean; a few seconds).
Command: `python3 -m unittest test_formal_lean_proof_memory_ceiling.TestMemoryCeilingTableMatchesRecord.test_wide_expr_ceiling_matches_policy`

Use the method-specific command, not the whole file. The whole file is also red on the
unrelated missing `bigbody_proof` record, which must not mask this part.

Green on EITHER branch counts as done only when the fit entry is in `formal/lean.py`
(fit branch) or the gap has been recorded in Status (gap branch). A green run with no
recorded branch is not done.

## Status

- Filed 2026-12-11 by the replan of
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part1.md`.
  Not started. Gated on the fresh measurement in
  `bugs/mid/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1-part1.md`.
- State verified 2026-12-11: the `wide_expr` record in `formal/proof_memory_peaks.json`
  has no `text_sha256` (peak 7987 MB, `ran_at` 2026-12-10T11:57:13Z, returncode 1), so
  the freshness check fails and no fit/gap verdict can be taken from it. `PROOF_MEMORY_MB`
  holds only `wide_recv: 8192`.
