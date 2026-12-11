# FORMAL x86 endtoend list_literal_index: add the freshness test for its proof-memory record

Part 1 of bugs/hard/FORMAL_x86_endtoend_list_literal_index_free_variables-part1.md (see its SPLIT line).
Part 2 of that split is FORMAL_x86_endtoend_list_literal_index_free_variables-part1-part2, which records the measurement.

## Goal

`test_formal_lean_proof_memory_ceiling.py` checks the `wide_expr` record for freshness
(`test_wide_expr_record_is_fresh`, plus its positive twin
`test_freshness_accepts_a_record_of_the_current_text`), and `bigbody_proof` has its
own pair. `list_literal_index` has no such check, so its stale record (`ran_at`
2026-12-10T13:17:45Z, `returncode` 1, `peak_rss_mb` 5018) passes nothing that matters.
Add the `list_literal_index` pair, in the same style, so part 2's measurement has
a test that can turn green.

The fix commit that the record must postdate is `28050468c`, committed
2026-12-10T05:18:23-08:00 (13:18:23Z).

## Acceptance

- `test_formal_lean_proof_memory_ceiling.py` has, in `TestMemoryCeilingTableMatchesRecord`:
  - `test_list_literal_index_record_is_fresh`: asserts `list_literal_index` is in
    `formal/proof_memory_peaks.json`, that its `ran_at` is later than 13:18:23Z on
    2026-12-10, that its `text_sha256` equals the sha256 of the text the current
    emitter regenerates, and that either `returncode` is 0 or the record names a
    Lean error other than `Expected type must not contain free variables`. It is
    RED until part 2 records a measurement, and the test's docstring says so, as
    `test_wide_expr_record_is_fresh` does.
  - `test_list_literal_index_freshness_accepts_a_record_of_the_current_text`: copies
    the record, sets its `text_sha256` to the current text's fingerprint, and passes
    it through the check. It is GREEN now.
- The check reuses the existing `_check_record_fresh` / `_current_text_sha` helpers.
  It does not add a second copy of the freshness logic (CLAUDE.md: consolidate).
  If the `ran_at` comparison belongs in `_check_record_fresh`, put it there, so
  `wide_expr` and `bigbody_proof` get it too.
- No change to `formal/proof_memory_peaks.json`, `formal/lean.py` or `tools/suite.py`.

## Done when

`python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_list_literal_index_freshness_accepts_a_record_of_the_current_text`

This is the cheap, green half and it runs in about 5 s (the existing
`test_freshness_accepts_a_record_of_the_current_text` takes 4.9 s, measured
2026-12-11). The red half is part 2's `Done when`.
