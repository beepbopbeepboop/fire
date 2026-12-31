# FORMAL x86 endtoend: wide_expr and list_literal_index proof-memory records stale (fingerprint drift)

## What

`test_formal_lean_proof_memory_ceiling.py` fails on master for the
`wide_expr` and `list_literal_index` records: the record's `text_sha256`
does not match the text the current x86-64 emitter produces.

Observed 2026-12-31 on master tip `ead165d7f` (worktree
`/Users/mrs/net/chatgpt/claude/work-12894`, branch
`work/bug-land-fix-rescue-formal-x86-endtoend-6` which is master + a doc-only
commit).

## Repro (quick, pure Python, no Lean run)

```
python3 tools/memslot.py --gb 8 --label x86-peak-record -- \
  python3 test_formal_lean_proof_memory_ceiling.py \
    TestMemoryCeilingTableMatchesRecord.test_over8gb_root_both_stems_elaborate_and_fit \
    TestMemoryCeilingTableMatchesRecord.test_wide_expr_record_is_fresh \
    TestMemoryCeilingTableMatchesRecord.test_wide_expr_ceiling_matches_policy
```

## Observed

- `wide_expr`: record sha256 `369348b7...`, current emitter `edd0e6df...`
  (record peak 2970 MB, ran_at 2026-12-25T12:17:32Z).
- `list_literal_index`: record sha256 `39fd3981...`, current emitter `38152e9a...`
  (record peak 2662 MB, ran_at 2026-12-25T19:51:43Z).
- `wide_recv` record matches current emitter (not failing).

The failures are fingerprint-staleness assertions (`_check_record_fresh`), not
over-ceiling/fit failures: the peaks themselves are well under the fit line.

## Expected

Records carry the `text_sha256` of the text the current emitter produces, so
the freshness checks pass.

## Next step

Re-measure the two stale stems alone under memslot and commit the refreshed
records (the harness writes `text_sha256`/peak/wall/ran_at). Heavy (~hours,
8 GB, Lean) — integrator/owner job, not a light worker:

```
python3 tools/measure_proof_peaks.py wide_expr        # alone, under memslot
python3 tools/measure_proof_peaks.py list_literal_index  # alone, under memslot
```

Then confirm `test_wide_expr_record_is_fresh`,
`test_wide_expr_ceiling_matches_policy`, and
`test_over8gb_root_both_stems_elaborate_and_fit` pass. Do NOT hand-write the
records.
