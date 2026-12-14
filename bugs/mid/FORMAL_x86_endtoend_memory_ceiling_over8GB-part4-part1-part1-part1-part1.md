# FORMAL x86 endtoend memory ceiling: run the wide_expr peak measurement on the split text and commit its record

Part 1 of `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1.md`
(see its SPLIT line). Siblings, NOT repeated here: `FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part2` (deleted)
(hoist the shared simp set; runs only if the peak misses the fit line) and the fit-decision
part `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part3.md`.

## Goal

The split text of `wide_expr` (`CHAIN_BLOCK = {"wide_expr": 16}`, 525225 chars) has never
been measured. Its only remaining step is the Lean peak run; the code for it is already
committed (`253aeeff2`, `554be63ef`). Run the measurement once, alone, and commit a fresh
`wide_expr` record in `formal/proof_memory_peaks.json` that carries the split text's
`text_sha256`. No code changes in this part.

## Acceptance

- `formal/proof_memory_peaks.json` has a `wide_expr` record written by
  `python3 tools/measure_proof_peaks.py wide_expr` on the current tree, with `peak_rss_mb`,
  `returncode`, `wall_s`, `ran_at` and `text_sha256` all from that run (not carried over from
  the stale record at commit `110db3d1a`, peak 7987 MB, which measured the pre-split text).
- The record's `text_sha256` equals the sha256 of the text the current emitter gives for
  `wide_expr`. The freshness test computes that value; it must match.
- The run is alone: no other `measure_proof_peaks.py` stem runs at the same time. The harness
  already passes `--minutes` to memslot (`MEASURE_MINUTES`, about 149 min); do not override it.
- The doc's Status records the measured `peak_rss_mb` and `peak - 6554` MB. The fit decision
  belongs to the fit-decision part, not here.
- Do NOT edit `formal/lean.py` (`PROOF_MEMORY_MB`, `CEILING_MAX_MB`) and do NOT edit
  `formal/x86_64_endtoend_test.py` in this part.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py::TestMemoryCeilingTableMatchesRecord::test_wide_expr_record_is_fresh`
(pure Python, no Lean run, a few seconds for the file).
Command: `python3 test_formal_lean_proof_memory_ceiling.py`

It is red on the current record, because the `wide_expr` record has no `text_sha256` field
(verified 2026-12-11). It goes green only when the new record is committed. A record that is
fresh by `ran_at` alone does not count: the test compares `text_sha256`.

Command for the measurement (heavy, about 2 hours wall at 8 GB, must run alone):
`python3 tools/memslot.py --gb 8 --minutes 150 --label wide-expr-split -- python3 tools/measure_proof_peaks.py wide_expr`
(the harness itself builds this wrapper via `job_argv`; `--dry-run` prints it without starting anything:
`python3 tools/measure_proof_peaks.py --dry-run`).

## Status

- Filed 2026-12-11 by the replan of `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1.md`.
  That doc's only remaining step is this measurement; no further code part is needed before it,
  so this is the single part.
- Placement note for the controller: the step is a single ~2 hour, 8 GB Lean run. It is filed
  at easy because the replan policy allows no other class, and its code is cheap; the run
  itself is the cost. The "run alone" rule above is the constraint that matters if it is scheduled
  alongside other work.
- Current state (2026-12-11): `test_wide_expr_record_is_fresh` fails with
  `'text_sha256' not found` in the `wide_expr` record. Its peak 7987 MB is the pre-split text.
  The fit line is peak <= 6554 MB.
- Exact next step: run the command under Done-when, alone. Then rerun the freshness test, commit
  the record, and record the peak and `peak - 6554` MB here. If the peak is above 6554 MB, the
  hoist part (`FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part2`, deleted) runs next; if it fits, the fit-decision part runs.
