# FORMAL x86 endtoend: wide_expr's peak record is stale (part 1)

Split from `bugs/hard/FORMAL_x86_endtoend_stale_peak_records_other_stems.md`
(hard — no slot: opus).

## Goal

`formal/proof_memory_peaks.json`'s `wide_expr` record must be a fresh
harness-measured record of the proof text the current emitter produces. On
HEAD `8c30b0f9d` (2026-12-24) the committed record (ran_at
2026-12-24T06:45:47+00:00, peak 3072 MB, text_sha256 `5763deda...`) is stale:
the current emitter produces `369348b7...`, so `_generate("wide_expr")`'s
text moved after the record was written (arm64 image-affecting codegen
landings, per the parent doc's Status).

Re-measure on the tree you are about to land, with the harness's own command:

    python3 tools/measure_proof_peaks.py wide_expr

Run it DIRECTLY, not inside a `tools/memslot.py --gb ...` wrapper: the
harness books its own reservation and wall budget, and an enclosing wrapper
puts memcap on the whole tree at its 20-minute default. Pass the stem
explicitly (a bare invocation writes every record). The harness refuses to
record a stale-on-arrival text (`assert_text_is_still_emitted`) or a
wall-killed run. It prints a `wide_expr: registration: ...` line naming the
`PROOF_MEMORY_MB["wide_expr"]` entry the measured peak implies; today the
table has `wide_expr: 6144` in `formal/lean.py`. Expected cost from the
2026-12-24 record: ~145 s wall, ~3.1 GB peak; run it on the same host format
the freshness test runs on (the proof text and fingerprint are
host-format-dependent).

## Acceptance

- `formal/proof_memory_peaks.json`'s `wide_expr` record is produced by the
  harness (schema passes `measure_proof_peaks.validate_record`: all
  `RECORD_FIELDS`, `mem_limit_mb` 8192, aware-UTC `ran_at`), and its
  `text_sha256` equals the sha256 of `_generate("wide_expr")`'s current text.
- `test_wide_expr_ceiling_matches_policy` passes: if the fresh peak derives a
  ceiling other than the table's current 6144 MB, update
  `PROOF_MEMORY_MB["wide_expr"]` (or remove the entry, if the peak exceeds
  the fit line) in the same commit and say why. `formal/lean.py` says what the
  new value is.
- The fix is committed, with the record and any table change together.

## Done when

Run the one quick test:

    python3 tools/memslot.py --gb 8 --label stale-peak-part1 -- python3 test_formal_lean_proof_memory_ceiling.py TestMemoryCeilingTableMatchesRecord.test_wide_expr_record_is_fresh

`test_formal_lean_proof_memory_ceiling.py` (repo root) regenerates the proof
text through clang and compares its fingerprint against the committed record;
it starts no Lean and takes about 0.4 s. It ends `OK` and exits 0; today it
fails with `AssertionError: '5763deda...' != '369348b7...'` (the second value
is the current emitter's text at HEAD `8c30b0f9d`; if a later landing moved it
again, the test names the new current value — re-measure on the landing tree).
