SPLIT: FORMAL_x86_endtoend_stale_peak_records_other_stems-part1, FORMAL_x86_endtoend_stale_peak_records_other_stems-part2, FORMAL_x86_endtoend_stale_peak_records_other_stems-part3, FORMAL_x86_endtoend_stale_peak_records_other_stems-part4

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
   stays red until it lands. Measure on the tree you are about to land:
   the text tracks the linked image (Status below, 2026-12-23), so a
   record measured on an older tree is stale on arrival.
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

2026-12-23 (rescue round for the part-4 family, task
fix-rescue-formal-x86-endtoend-memory-ceiling-over8gb-part-2): the verdict on
master cf0f6f0db (clean checkout, memslot gb8) is unchanged -- 27 tests,
1 failure, `test_bigbody_record_is_fresh` (record a09ba53a..., current
fc82be78... at that tip); the three x86 stems' 2026-12-23 records are fresh
there. The rescue branch's residual doc (its tip 665da776e) is NOT carried
onto this branch: this doc already carries bigbody (the one-doc-per-bug
ruling above stands), and this entry carries its findings forward instead.
What this round established, so the re-measure round need not re-derive it:

- The record was honest when written. Regenerating the bigbody_proof text at
  e6bd464b6 -- master at the record's run start, 2026-12-13 -- reproduces
  a09ba53a... exactly, on this host. The text moved only afterwards.
- The Open question above is answered for the record staleness: the move is
  the emitter faithfully tracking the linked image, NOT a regression. The
  proof text embeds the image's machine code (`bigbody_code_blocks`); every
  move measured is BL call-offset bytes inside those blocks -- the program's
  own code is byte-identical apart from the offset fields, and the text
  length never moved (1174601 chars at e9339b78, cc3b5fc5 and fc82be78
  alike). The offsets shift because the linked image changes size, and both
  drivers are intended pipeline changes: e9339b78 -> cc3b5fc5 is afdc0f6d1
  in one step (CODEGEN: a double spread through a callable PARAMETER travels
  as a box word; its parent 86d839920 measures e9339b78..., it measures
  cc3b5fc5...), and cc3b5fc5 -> fc82be78 is merge 56de63d6f stacking that
  codegen fix (local side 2a6faf6ba: cc3b5fc5...) with origin's batch
  (origin side fc803b697, the runtime entry-point additions with a5533a893:
  c0efe750...) -- each side alone measures a different text, the merge a
  third. Re-measuring is therefore the right next step; no emitter fix is
  owed first.
- Moving-target caveat for the heavy run: the bigbody text moved twice
  between 07:47 and 09:52 on 2026-12-23 (e9339b78 -> cc3b5fc5 -> fc82be78),
  tracking arm64-image-affecting landings, while the x86 stems stayed fresh
  throughout. A bigbody record is fresh only on the tree it lands on; later
  arm64-image landings re-stale it -- the mechanism working as designed (the
  proof describes the image as it is), not a new bug. Measure on the tree
  you are about to land, and expect the fingerprint to move again if more
  image work lands before the gate runs.
- Input for the stale cost-baseline pins bug (the wide_expr char pin
  drifting; shared root cause; its resolution is that bug's own round, not
  this one): the current wide_expr text on this host (385818 chars, 3015a5...)
  IS the faithful current emission -- the fresh record carries it. But the
  char pin (385659) was already +158 off at d7a7c2b7d, where this host
  measures 385817 (3ffcea5a..., Mach-O shape): the pin staleness is not
  only recent drift, and the "a834be -> 3015a5" move above compares across
  host formats -- a834be is presumably the Linux/ELF-shape text d7a7c2b7d
  measured on Linux (the platform caveat above), while this host measures
  3ffcea5a... at that commit; the text is host-format-dependent per the pin
  table's own note. Establish the pin's last valid measurement on the
  matching host format before refreshing the pins; do not read +159 as one
  recent drift.
