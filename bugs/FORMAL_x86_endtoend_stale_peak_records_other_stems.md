# FORMAL x86 endtoend: peak records for bigbody_proof, list_literal_index, wide_recv are stale

Found while rescuing FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1
(wide_expr, now re-measured and green). Same mechanism, other stems.

## Symptom

`python3 test_formal_lean_proof_memory_ceiling.py` on master (2026-12-23) has 5
failures, each a `text_sha256` mismatch: the record in
`formal/proof_memory_peaks.json` was measured on a proof text the current
emitter no longer produces.

- `test_wide_recv_record_is_fresh`: record `74e3ffba...`, current `610f91f0...`
- `test_list_literal_index_record_is_fresh`,
  `test_list_literal_index_clean_record_backs_its_entry`,
  `test_over8gb_root_both_stems_elaborate_and_fit (stem='list_literal_index')`:
  record `0ce71c93...`, current `722eefc0...`
- `test_bigbody_record_is_fresh`: record `a09ba53a...`, current `e9339b78...`

(`test_wide_expr_*` is green after d6a2b1852.)

## Expected

Each record's `text_sha256` equals the sha256 of `_generate(stem)`'s text, and
the peak fits its `PROOF_MEMORY_MB` entry.

## Next step (exact)

For each stem, alone, one at a time:

1. `python3 tools/measure_proof_peaks.py --dry-run <stem>` to confirm argv.
2. `python3 tools/measure_proof_peaks.py <stem>` (the harness wraps memslot
   itself; do not put it inside `memslot --gb`). Measured costs on 2026-12-23:
   wide_recv about 46 s, wide_expr 53 s, list_literal_index several minutes
   (329 s on d7a7c2b7d), bigbody_proof unknown.
3. Re-run the test file; if a `PROOF_MEMORY_MB` entry changes, say so in the
   commit and check `test_over8gb_root_both_stems_elaborate_and_fit`.

Do not pass no stem argument: that writes every record.

## Open question

Why the emitter text moved after each record was measured is not established.
wide_expr's text moved from a834be... (the text d7a7c2b7d measured) to
3015a5... (385818 chars now; deterministic across PYTHONHASHSEED). The older
pre-split text was 525225 chars (ca5df7...). The commits between the old
records and now include codegen changes (for example 81d48f874, 501b48c30,
e95a9397a). If the move is a regression rather than an intended change, that
needs its own look; re-measuring only makes the records fresh again.
