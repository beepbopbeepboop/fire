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
- 2026-12-13 (branch `work/a20n204-formal-x86-endtoend-memory-cei`,
  base `8b1cdeee2`): PLANNING round. The sole remainder is the heavy
  alone measurement owned by the integrator; no Lean peak run was
  started here, no record was hand-written, and no memclass or ceiling
  was changed. What landed for this locus before this round, checked
  by ancestry against the base: the Decision B split (`253aeeff2`,
  `554be63ef`, `CHAIN_BLOCK = {"wide_expr": 16}`), the harness text
  fingerprint (`b3b57e5f4`) and fingerprint freshness check
  (`925df4669`), the shared-simp hoist (`e9c9f0b47`, landed adapted in
  `0106cfa79`), and the restored hoisted cost pins (`4054a59d8`).
  Not relied on: lane commits that are not ancestors of the base —
  `65f92a36a` (sibling stem pin), `9b992f100` (pre-hoist preflight:
  its 525226-char fingerprint describes text the hoist replaced),
  `ed7ef41d2` (superseded on master by `4054a59d8`), and `6cb88fc19`
  (an attempted peak run that recorded nothing: an outer 150-minute
  wrap ended it at ~148 minutes under fleet load and the hoist
  changed the text mid-run, so its truncated peak was correctly
  refused by the harness).
- 2026-12-13 measurements (quick tests only, each under
  `tools/memslot.py --gb 8`; no Lean elaboration run):
  the current emitter's `wide_expr` text through the harness's own
  generation path is 408831 chars (the filed 525225 figure is the
  pre-hoist split text; 525226 was its one-char measured drift),
  sha256 `7e9f240c3f40cf0e94ef249fd6fc07bc65f6ec45d974ad20e48baebe17627241`,
  with 62 `have hblk` runs. The committed `wide_expr` record is still
  the stale one (peak 7987 MB, returncode 1, wall 5641.98 s,
  `ran_at` 2026-12-10T11:57:13Z, and no `text_sha256`/`error` fields),
  so it pins nothing. Named test
  `test_formal_lean_proof_memory_ceiling.py`: 19 ran, 15 ok, 4 FAIL —
  `test_wide_expr_record_is_fresh` and
  `test_wide_expr_ceiling_matches_policy` fail on the missing
  fingerprint exactly as designed, and the other two failures are the
  sibling stems' freshness checks (their records predate the hoisted
  text; not this part's locus and not fixed by this part's run). The
  synthetic current-text freshness pins pass, so the check accepts
  what the integrator's record must carry. Cost pins
  (`test_formal_x86_endtoend_hval_cost_baseline.py`): 2/2 ok, the
  `wide_expr` pin matching the 408831 chars measured above. Suite
  memclass ratchet (targeted checks in `test_suite.py`, including the
  rule that `--apply-peaks` trusts only PASSED runs of at least 2 s):
  19 checks pass, 0 fail; the census shows the whole-corpus job at
  6.10 GB measured -> `module` (24 GB, 3.9x), 0 over-provisioned. That
  job's class stands as measured; the per-proof peak below is a
  different measurement and must never re-class it.
  `PROOF_MEMORY_MB` carries no `wide_expr` entry, correctly for this
  part (entry is the next part's decision, on a fresh record only).
- Integrator steps, in order (the measurement must run ALONE):
  1. Freeze the emitter. Regenerate the `wide_expr` text and confirm
     its sha256 still equals the one recorded above; if it differs,
     stop — a record written for other text is stale on arrival.
     Change nothing in the emitter for this part.
  2. Run the harness directly (it books its own 8 GB reservation,
     `--minutes 149` inner cap around `lean -M 8192`, 9000 s wall
     budget): `python3 tools/measure_proof_peaks.py wide_expr`.
     Do not wrap it in an outer memslot (the harness launch contract
     says an outer wrap's default wall limit kills the run
     mid-elaboration); if fleet accounting requires a wrap, its
     minutes must exceed 149 plus setup (>= 160), never 150.
  3. The harness writes the `wide_expr` record into
     `formal/proof_memory_peaks.json` itself (schema-validated). A
     wall-killed or peak-less run records nothing — never hand-write
     a record. On success, note its peak, `peak - 6554`, returncode
     and error, wall time, `ran_at`, and `text_sha256`.
  4. Decision belongs to the next part, not this one: peak <= 6554
     MB enters `PROOF_MEMORY_MB` at `proof_ceiling_mb(peak)` there;
     a larger or refused record keeps the stem out (a refused run
     backs no entry). Do not edit `PROOF_MEMORY_MB`, do not raise
     `CEILING_MAX_MB`, do not touch the emitter in this part.
  5. Verify under `tools/memslot.py --gb 8`:
     `python3 test_formal_lean_proof_memory_ceiling.py` — the two
     `wide_expr` failures above turn green in either branch (the
     sibling-stem freshness failures may remain; they are other
     parts' remainders, so do not claim the whole file green), and
     the cost-baseline pins stay 2/2. If a later gate log reports
     peak drift for the whole-corpus job, update its table only via
     `python3 tools/suite.py --apply-peaks build/suite.log`
     (preview with `--dry-run`; only PASSED >= 2 s runs are trusted).
  6. When step 5 shows both `wide_expr` tests green, delete this doc
     in the same commit as the record and run the dangling-doc-refs
     ratchet to zero new citations.
