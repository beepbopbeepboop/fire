SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1

# FORMAL x86 endtoend memory ceiling: measure the split wide_expr text and commit its record

Part 1 of `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.md`
(see its SPLIT line).

## Goal

Measure the peak Lean RSS of the CURRENT `wide_expr` proof text (the 16-step
`have hblk` split, `CHAIN_BLOCK = {"wide_expr": 16}`, 525225 chars) and commit
a record that carries that text's fingerprint. Nothing else in this part
changes code. The measurement decides which later part runs: if the peak fits
the 6554 MB line, part 3 enters `wide_expr` into `PROOF_MEMORY_MB`; if not,
part 2 (hoisting the shared simp set) runs first.

The stale record (peak 7987 MB, commit 110db3d1a) measured the PRE-split text,
so it says nothing about the split. Do not re-use it.

## Acceptance

- `formal/proof_memory_peaks.json` has a `wide_expr` record written by
  `python3 tools/measure_proof_peaks.py wide_expr` on the current tree, with
  `peak_rss_mb`, `returncode`, `wall_s`, `ran_at`, and `text_sha256` (the
  fingerprint of the text the current emitter produces) all fresh.
- The run is HEAVY: about 2 hours wall at 8 GB under `tools/memslot.py`. The
  harness already passes `--minutes 150` to memslot. It must run ALONE, not in
  a parallel batch with other proof stems.
- Record the measured peak and `peak - 6554` MB in this doc's Status, whether
  or not it fits. Do NOT raise `CEILING_MAX_MB`. Do NOT edit `PROOF_MEMORY_MB`
  in this part; that belongs to part 3.
- Do not change `x86_64_endtoend_test.py` in this part. The record must be for
  the text as it stands; if the emitter changes, the record is stale again.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py` (pure Python, no Lean run).
Command: `python3 test_formal_lean_proof_memory_ceiling.py`

`test_wide_expr_record_is_fresh` regenerates the `wide_expr` text through the
harness's own `_generate` (no Lean) and compares its sha256 with the record's
`text_sha256`. It is red on the current record by design (the record predates
the fingerprint field) and goes green only when the record committed here
carries the split text's fingerprint.

## Status

- Filed 2026-12-10 by the replan of
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.md`.
  Stale baseline: peak 7987 MB from a run that measured the pre-split text.
  Needed for the fit: peak <= 6554 MB.
