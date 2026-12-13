# FORMAL: `bigbody_proof` record in `formal/proof_memory_peaks.json` describes an older emission

## Symptom

On master (HEAD 2026-12-13), this test is red:

    python3 -m unittest test_formal_lean_proof_memory_ceiling.TestMemoryCeilingTableMatchesRecord.test_bigbody_record_is_fresh

    AssertionError: 'b433383ace9d3faf22aff1c1b2b15e0b1550175732bfbd03a36795d880ca3c5c' != '5dc64b1a7495c80c63274e07ef77cc14be95a97db07ff234c05ffaecf7a2a031'

The committed record (`formal/proof_memory_peaks.json`, `bigbody_proof`) has
`text_sha256` `b4333…`, while the current `bigbody_proof` emission hashes to
`5dc64…`. The record was measured on an earlier text, so its peak
(`peak_rss_mb` 6144, `ran_at` 2026-12-13T10:39:54Z) describes a proof that no
longer exists. The registered ceiling `PROOF_MEMORY_MB["bigbody_proof"]`
(7680, commit 21bdafe6d) rests on that stale peak.

The sibling records are in the same state: `wide_expr` and `wide_recv` have
no `text_sha256` at all, and `list_literal_index` fails its freshness check
too (see `bugs/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4*.md`). Those
are tracked by their own docs; this doc covers the `bigbody_proof` record only.

## Found by

Assessing a rescued branch (`work/fix-rescue-formal-eval-eq-mojo-bridge-red-on-head-part2-pa-2`,
doc `LAND-fix-rescue-formal-eval-eq-mojo-bridge-red-on-head-part2-pa-2`). That
branch was obsolete: master already landed part 1 (96258d860) and the
bigbody registration (21bdafe6d), so its pin test is superseded.

## Expected

`test_bigbody_record_is_fresh` passes: the `bigbody_proof` record's
`text_sha256` equals the current `bigbody_proof` text, and its peak and
ceiling are measured on that text.

## Next step

1. Re-measure, alone, under the wrapper, as the harness documents:
   `python3 tools/memslot.py --gb 8 --label bigbody -- python3 tools/measure_proof_peaks.py bigbody_proof`
   (about 422 s wall, 6.1 GB peak in the last run; this is a heavy Lean run, so
   the integrator should run it, not a light worker).
2. Commit the new record. If `proof_ceiling_mb(new_peak)` differs from 7680,
   update `PROOF_MEMORY_MB["bigbody_proof"]` in `formal/lean.py` to match, or
   drop the stem if the policy now returns `None`.
3. `test_bigbody_record_is_fresh`, `test_bigbody_ceiling_matches_policy` and
   `test_bigbody_registration_boundary` must then pass together.

Whether `bigbody` passes Lean with 0 sorries is the integrator's `formal_sweep`
verdict, not part of this doc.
