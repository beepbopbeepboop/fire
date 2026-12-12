# FORMAL x86 endtoend list_literal_index: record a fresh measurement of its proof memory

Part 2 of bugs/hard/FORMAL_x86_endtoend_list_literal_index_free_variables-part1.md (see its SPLIT line).
Depends on FORMAL_x86_endtoend_list_literal_index_free_variables-part1-part1 (the freshness test).

## Goal

Replace the stale `list_literal_index` record in `formal/proof_memory_peaks.json` with
a measurement of the CURRENT generated proof text, taken after the `hcnt{k}` shift-count
fix (`28050468c`). Then the verdict is a fact in the tree: either the file elaborates,
or it fails with a named Lean error.

This is a heavy operation (roughly 26-78 minutes, 8 GB, `lean` under
`tools/memslot.py --gb 8`). It is not a code change. Whoever holds the heavy slot runs it;
a light worker does not. The part is done when the record is committed and the
freshness test is green.

## Acceptance

- Run, under the memslot wrapper that the tool itself applies:
  `python3 tools/measure_proof_peaks.py list_literal_index`
  It writes the `list_literal_index` record into `formal/proof_memory_peaks.json`.
  Do not hand-edit the record.
- The record is committed with `ran_at` later than 2026-12-10T13:18:23Z and
  `text_sha256` matching the current emitter's text (the freshness test checks both).
- If `returncode` is 0: the file elaborates. Quote `peak_rss_mb` and `wall_s` in the
  commit message. Nothing else changes in this part.
- If `returncode` is non-zero: read the Lean error from the run output.
  - If it is `Expected type must not contain free variables`, the `hcnt{k}` fix did
    not land on this text. Stop. Report it as a finding: the parent doc's
    `## What was actually wrong` is wrong. File a bug doc in `bugs/` for it, and cite
    that doc in the record commit.
  - Otherwise, file a bug doc under `bugs/` named for the new error (check `bugs/`
    first for an existing doc on that error and do not duplicate it), and cite it in
    the record commit.
- Do not change `PROOF_MEMORY_MB` in `formal/lean.py` in this part. That is part 2 of
  the original split (`FORMAL_x86_endtoend_list_literal_index_free_variables-part2`).
- Do not delete `bugs/hard/FORMAL_x86_endtoend_list_literal_index_free_variables.md` or the
  `-part1` original in this part.

## Done when

`python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_list_literal_index_record_is_fresh`

It must pass after the record is committed. Until then it is RED by design. Its
negative-case rule (returncode 0, or a named non-free-variables error) is what decides
the verdict above.
