# FORMAL x86 endtoend: bigbody_proof's peak record is stale

Found while rescuing FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1
(wide_expr, now re-measured and green). Same mechanism, other stems.

## Symptom

`python3 test_formal_lean_proof_memory_ceiling.py` on master has 1 failure,
a `text_sha256` mismatch: the record in `formal/proof_memory_peaks.json`
was measured on a proof text the current emitter no longer produces.

- `test_bigbody_record_is_fresh`: record `a09ba53a...` (2026-12-13),
  current `e9339b78...` (re-checked 2026-12-23 on the tree this doc was
  updated on).

The other two stems this doc was filed for are re-measured and green
(2026-12-23, ADAPT of `work/bug-land-fix-rescue-formal-x86-endtoend`):

- `test_wide_recv_record_is_fresh`: peak 2970 MB (was 3277 MB, x86_64
  Linux), fingerprint now `610f91f0...`, rc 0, wall 52.2 s.
- `test_list_literal_index_record_is_fresh`,
  `test_list_literal_index_clean_record_backs_its_entry`,
  `test_over8gb_root_both_stems_elaborate_and_fit (stem='list_literal_index')`:
  peak 2458 MB (was 2970 MB), fingerprint now `722eefc0...`, rc 0,
  wall 401.6 s, ran_at postdates the hcnt{k} fix gate.
  (`test_wide_expr_*` has been green since d6a2b1852.)

All three peaks stay under the 6144 MB floor, so `PROOF_MEMORY_MB` is
unchanged.

## Expected

The record's `text_sha256` equals the sha256 of `_generate(stem)`'s text,
and the peak fits its `PROOF_MEMORY_MB` entry.

## Next step (exact)

`bigbody_proof`, alone:

1. `python3 tools/measure_proof_peaks.py --dry-run bigbody_proof` to confirm argv.
2. `python3 tools/measure_proof_peaks.py bigbody_proof` (the harness wraps memslot
   itself; do not put it inside `memslot --gb`). Expected cost: about 50 minutes
   wall and about 6.2 GB peak, from the 2026-12-13 record (rc 0, peak 6246 MB,
   wall 3086.2 s) -- carried over from the residual doc of the dropped
   `work/bug-land-fix-rescue-formal-x86-endtoend` branch. This is a heavy
   integrator's run, not a light worker's; `test_bigbody_record_is_fresh`
   stays red until it lands.
3. Re-run the test file; if a `PROOF_MEMORY_MB` entry changes, say so in the
   commit and check `test_over8gb_root_both_stems_elaborate_and_fit`.

Do not pass no stem argument: that writes every record.

Platform caveat (carried over from the same dropped branch): the 2026-12-23
wide_recv/list_literal_index records were measured on an arm64 Darwin host
(Lean 4.32.2, `-M 8192`, through the harness's memslot wrapper); the records
they replace came from an x86_64 Linux host. The peaks differ by about 10%.
The integrator's canonical run should replace them if it runs on Linux.

## Open question

Why the emitter text moved after each record was measured is not established.
wide_expr's text moved from a834be... (the text d7a7c2b7d measured) to
3015a5... (385818 chars now; deterministic across PYTHONHASHSEED). The older
pre-split text was 525225 chars (ca5df7...). The commits between the old
records and now include codegen changes (for example 81d48f874, 501b48c30,
e95a9397a). If the move is a regression rather than an intended change, that
needs its own look; re-measuring only makes the records fresh again.

**Resolved for wide_expr and list_literal_index (2026-12-23, cost-baseline
fix).** The Mach-O text of both stems moved with the x86-64 codegen churn
since the pins were set (`formal/x86_64_codegen.py`, plus the Python-program
lane's commits); the ELF text did not move (`_ELF_PINS` still matches it).
The current texts (sha256 `3015a501...` and `722eefc0...`) were proved by
Lean 4.32.2 on arm64-darwin with returncode 0 (the records above), so the
move is intended codegen output, not a proof-breaking regression. The
cost-baseline pins were refreshed to the measured Mach-O counts. bigbody_proof's
text move is not covered by this resolution and stays open with this doc.

## Status

2026-12-23: wide_recv and list_literal_index re-measured and landed (ADAPT of
work/bug-land-fix-rescue-formal-x86-endtoend, whose own LAND doc is deleted
with it); this doc narrowed to bigbody_proof, the one stem still stale. The
landed records are the arm64-Darwin measurements from that branch
(991fb92da), their fingerprints verified against the current emitter on the
landing tree. The branch's separate bigbody residual doc was NOT landed:
this doc already carries bigbody (one doc per bug), and its cited "current"
fingerprint (9a89892e..., read off `bridge_proof.generate_proof`) is not the
value the freshness test checks (`_generate` -> e9339b78...).
