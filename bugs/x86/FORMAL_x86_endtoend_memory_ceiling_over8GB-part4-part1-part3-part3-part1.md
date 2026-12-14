# FORMAL x86 endtoend memory ceiling: audit the wide_expr fit prerequisite and record the post-entry corpus verdict

Part 1 of `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3.md`
(see its SPLIT line). This is the prerequisite half of that doc's work: it produces the
branch classification and the quoted corpus verdict that parts 2 and 3 of this SPLIT
consume. It makes no `tools/suite.py` edit itself. Siblings already on disk and NOT
repeated here: `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part1-part1.md`
(the fit entry in `PROOF_MEMORY_MB`, this part's fit precondition),
`bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1-part1.md` (the fresh
`wide_expr` measurement), and
`bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part2.md` (the parent
doc's gap branch).

## Goal

Classify this line definitively, on the committed tree, and record the classification
(and, on the completed fit branch, the integrator's corpus verdict) in this doc's Status:

- NOT-READY: the `wide_expr` record is not fresh, so no fit/gap verdict exists yet.
- GAP: the record is fresh, `formal.lean.proof_ceiling_mb(peak)` is `None`, and
  `wide_expr` correctly stays out of `PROOF_MEMORY_MB`.
- FIT, no verdict yet: the entry is in `PROOF_MEMORY_MB` at its derived ceiling, but no
  post-entry `formal-x86-endtoend` corpus verdict is on record.
- FIT-CHANGED / FIT-UNCHANGED: the entry is in, a post-entry verdict is quoted below,
  and its FAIL count differs from / equals the leading count of the
  `formal-x86-endtoend` `expect=` marker in `tools/suite.py`.

Parts 2 and 3 of this SPLIT key off this classification; neither may re-derive it by
arithmetic on the marker's prose.

## Acceptance

- Run the branch-complete strict test named under Done when. Interpret its result
  exactly:
  - Red at `_check_record_fresh` (missing/mismatched `text_sha256`): NOT-READY. Record
    a dated Status entry here saying so (record `peak_rss_mb`/`ran_at` as committed,
    for identification only — a stale peak decides nothing), touch nothing in
    `formal/lean.py`, `formal/proof_memory_peaks.json` or `tools/suite.py`, do not
    hand-edit the record, and finish `CONTROL-STATUS: PARTIAL` naming the integrator
    measurement (the sibling measurement doc above) under NOT DONE.
  - Green with derived ceiling `None` (the test's absence half: `wide_expr` absent from
    `PROOF_MEMORY_MB`, resolver falls back to `LEAN_MEMORY_MB`): GAP. Record in Status
    the fresh peak, the derived ceiling (`None`), and `peak - 6554` MB over the fit
    line. Touch nothing in `tools/suite.py`. Parts 2/3 close inapplicable off this
    entry; the parent doc's gap part above owns the gap itself.
  - Green with a derived ceiling (the test's entry half:
    `PROOF_MEMORY_MB["wide_expr"]` equals `proof_ceiling_mb(peak)` and
    `proof_memory_mb("wide_expr.lean")` agrees): FIT. Record the peak, the derived
    ceiling, and the commit that landed the entry.
- On FIT only, find the post-entry verdict: an integrator run of the
  `formal-x86-endtoend` suite job (`python3 formal/x86_64_endtoend_test.py`, module
  class) made after the entry landed (its printed summary shape is
  `PASS=%d FAIL=%d of %d`). Look where the integrator's runs are recorded — the tree's
  `build/suite.log` formal-x86-endtoend entry and any verdict quoted in the fit
  sibling's Status — and take the verdict's date/commit ordering from there, not from
  `ran_at` alone.
  - No post-entry verdict exists: record a dated Status entry here stating that, the
    exact job still needed, and no count guess; touch nothing in `tools/suite.py`;
    finish `CONTROL-STATUS: PARTIAL` naming
    `python3 formal/x86_64_endtoend_test.py` (the formal-x86-endtoend job, module
    class) under NOT DONE. A light worker must not start that heavy run.
  - A verdict exists: quote it in this doc's Status — date, the exact printed
    `PASS=`/`FAIL=` summary line, `wide_expr`'s own case verdict, and the marker's
    leading count at the time — then classify FIT-CHANGED if its FAIL count differs
    from that leading count, FIT-UNCHANGED if it is equal. Derive nothing by
    arithmetic on the old prose.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py::TestMemoryCeilingTableMatchesRecord::test_wide_expr_ceiling_matches_policy`
(pure Python plus the emitter text regeneration the freshness helper already does;
no Lean run, seconds).
Command: `python3 -m unittest test_formal_lean_proof_memory_ceiling.TestMemoryCeilingTableMatchesRecord.test_wide_expr_ceiling_matches_policy`

Use the method-specific command, not the whole file: the whole file is also red on
unrelated stems (e.g. `bigbody_proof`), which must not mask this branch.

Done means: the command is green in the fit mode (entry asserted at the derived
ceiling) with a FIT-CHANGED or FIT-UNCHANGED classification and its quoted verdict
recorded in Status below, or green in the gap mode (absence asserted) with the GAP
record in Status. Green with no recorded classification is not done. A red freshness
failure is the NOT-READY outcome: record it and finish PARTIAL as above, never by
editing the record.

## Status

- Filed 2026-12-12 by the replan of
  `bugs/x86/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3-part3.md`.
  Not started. Classification as of filing, verified 2026-12-12: NOT-READY and not
  yet GAP or FIT — `wide_expr` is absent from `PROOF_MEMORY_MB` (the table holds only
  `wide_recv: 8192`, `formal/lean.py:395-397`), its committed record has no
  `text_sha256` (peak 7987 MB, `ran_at` 2026-12-10T11:57:13Z, returncode 1), and the
  Done-when command above fails at `_check_record_fresh` on that missing field
  (1 test, FAIL). The `formal-x86-endtoend` marker still reads "3 of 68"
  (`tools/suite.py:3728`).
- Exact next step: land the sibling measurement and the fit/gap entry parts, rerun
  the Done-when command, then take the GAP or FIT row above exactly once.
