SPLIT: FORMAL_x86_endtoend_list_literal_index_free_variables-part1-part1 (the freshness test -- landed 2026-12-11, doc deleted with the fix), FORMAL_x86_endtoend_list_literal_index_free_variables-part1-part2

# FORMAL x86 endtoend list_literal_index: measure the whole generated file and record the verdict

Part 1 of bugs/hard/FORMAL_x86_endtoend_list_literal_index_free_variables.md (see its SPLIT line).

## Goal

The shift-count fix (the walk's `hcnt{k}` facts and the `rw` that makes `hs{k+1}`
carry the literal count) is proved on the three blocks the text and elaboration
tests cover (`hval40`, `hval60`, `hval86`). The whole 5529-line
`list_literal_index` file has never been elaborated since that fix. Measure it
once, and record the result in `formal/proof_memory_peaks.json` so the verdict is
a fact in the tree rather than prose in a bug doc.

The record must say one of two things:

- the file elaborates (`returncode` 0, or a counted hole only), or
- it fails with a NEW named Lean error, which then becomes its own bug doc.

The existing record (`ran_at` 2026-12-10T13:17:45, `returncode` 1, `peak_rss_mb`
5018) predates the fix, so it is stale and must be replaced.

## Acceptance

- `formal/proof_memory_peaks.json` has a `list_literal_index` record whose
  `ran_at` is later than the commit that landed the `hcnt{k}` fix, produced by
  `python3 tools/measure_proof_peaks.py list_literal_index` (it wraps `lean` in
  `tools/memslot.py --gb 8`).
- If the record's `returncode` is non-zero, the Lean error it names is NOT the
  `Expected type must not contain free variables` error. If it is, the fix did
  not land and the parent doc's `## What was actually wrong` is wrong.
- The measurement is NOT entered in `formal/lean.py::PROOF_MEMORY_MB` by this
  part. That decision is part 2.
- If the new error is a different one, a bug doc is filed under `bugs/` named
  for the new error, and this part's record commit cites it.

## Done when

`python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_list_literal_index_record_is_fresh`

This test does not exist yet. The part adds it, in the same style as the
existing `test_wide_expr_record_is_fresh` (the `ran_at` must be newer than the
fix commit, the record must carry `text_sha256` matching the current generated
text, and `returncode` must be 0 OR the record must name a non-free-variables
error). It must pass after the measurement is recorded.

The measurement itself is a heavy run (roughly 26-78 minutes, 8 GB). A light
worker does not run it. The integrator runs it under the memslot wrapper; this
part's work is the test, the record commit, and the filed bug doc if the error
has changed.
