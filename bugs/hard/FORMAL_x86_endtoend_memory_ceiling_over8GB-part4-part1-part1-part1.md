SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1-part1

# FORMAL x86 endtoend memory ceiling: record the peak of the split wide_expr text (integrator run)

Part 1 of `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1.md`
(see its SPLIT line). Siblings already on disk and NOT repeated here:
the simp-set hoist (landed 2026-12-12 as the per-path `x86_simp` macro; it
ran ahead of the split-text peak measurement, whose post-hoist re-measurement
the integrator still owns) and
`bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md` (the fit
decision: `PROOF_MEMORY_MB` entry or gap record).

## Goal

The split text of `wide_expr` (`CHAIN_BLOCK = {"wide_expr": 16}`, 525225 chars) has
never been measured. Its only remaining step is the Lean peak run, and the code for
it is already committed. Commit a fresh `wide_expr` record in
`formal/proof_memory_peaks.json` that carries the split text's `text_sha256`.

This part is NOT a light-worker part. The run is about 2 hours wall at 8 GB under
`tools/memslot.py`, and a worker must not start it (CLAUDE.md, verification policy).
The worker's job is to stop with `CONTROL-STATUS: PARTIAL` and name the run under
`NOT DONE`, so the integrator runs it alone. The worker may also run the cheap
freshness test below to show the current state.

## Acceptance

- `formal/proof_memory_peaks.json` has a `wide_expr` record written by
  `python3 tools/measure_proof_peaks.py wide_expr` on the current tree, with
  `peak_rss_mb`, `returncode`, `wall_s`, `ran_at` and `text_sha256` all from that run.
- The run started on a tree whose emitter produces the split text (the commits
  `253aeeff2` and `554be63ef` and everything after them). Check the text fingerprint
  before the run: `text_sha256` in the new record must equal the sha256 of the text the
  current emitter gives for `wide_expr`, which the freshness test computes.
- The run is alone, under the memslot wrapper (`--minutes 150`), not in a batch.
- The doc's Status records the peak and `peak - 6554` MB. The fit decision itself
  belongs to part 3 (`…-part4-part1-part3`), not here.
- No change to `formal/lean.py` (`PROOF_MEMORY_MB`, `CEILING_MAX_MB`) and no change
  to `formal/x86_64_endtoend_test.py` in this part.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py::TestMemoryCeilingTableMatchesRecord::test_wide_expr_record_is_fresh`
(pure Python, no Lean run, about 3 s for the whole file).
Command: `python3 test_formal_lean_proof_memory_ceiling.py`

It is red on the current record, which predates the fingerprint field (verified
2026-12-11). It goes green only when the integrator's record is committed. A record
that is fresh by `ran_at` alone does not count: the test compares `text_sha256`.

## Status

- Filed 2026-12-11 by the replan of
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1.md`.
  The only missing step is the heavy measurement. Everything else (text split,
  fingerprint field, freshness test) is already committed, so no further code part
  is needed before the run.
- Current state (2026-12-11, `python3 test_formal_lean_proof_memory_ceiling.py`):
  `test_wide_expr_record_is_fresh` fails because the `wide_expr` record has no
  `text_sha256`. Its peak 7987 MB is the pre-split text and says nothing about the
  split text. Needed for the fit: peak <= 6554 MB.
- Exact next step (integrator): `python3 tools/memslot.py --gb 8 --minutes 150 --label
  wide-expr-split -- python3 tools/measure_proof_peaks.py wide_expr`, alone. Then
  rerun the freshness test, commit the record, and record the peak here. If the
  peak is above 6554 MB, part 2 (hoist) runs next; if it fits, part 3 runs.
