SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1, FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part2

# FORMAL x86 endtoend memory ceiling over 8GB: re-measure both stems and enter the fits in PROOF_MEMORY_MB

Part 4 of bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB.md (see its SPLIT line).
Depends on parts 2 and 3 (each stem independently: a stem whose part did not
land, or whose peak did not drop, stays out of the table and this part reports
that instead of forcing it in).

## Goal

Close the parent doc's step 2: after the part 2 / part 3 cost reductions,
re-measure each stem's real Lean peak and give every stem that now fits its
per-proof ceiling. The measurement is the heavy step (2231 s / 1587 s wall in
the 2026-11-24 records) and belongs to the integrator's run, not a fast-tier
test; the harness already wraps each `lean` in `tools/memslot.py --gb 8`:

    python3 tools/measure_proof_peaks.py wide_expr
    python3 tools/measure_proof_peaks.py list_literal_index

A stem fits iff `formal.lean.proof_ceiling_mb(peak)` is not `None`, i.e.
measured peak ≤ 6554 MB (ceil_to_512 of peak × 1.25 ≤ `CEILING_MAX_MB` 8192;
6555 already returns `None`). For each fitting stem, add
`PROOF_MEMORY_MB[stem] = proof_ceiling_mb(peak)` in `formal/lean.py` and let
the refreshed record in `formal/proof_memory_peaks.json` carry the new peak,
returncode, and wall time. A stem still over 6554 MB stays out of the table —
`test_table_matches_the_measured_peaks` already asserts exactly that — and
this part then reports the remaining gap (measured peak vs 6554) rather than
raising `CEILING_MAX_MB`, which is the machine-wide memslot reservation and
not this bug's to move.

If a stem now elaborates to `PROVED` (or `PROVED` with a counted hole) in the
corpus run, update the `formal-x86-endtoend` `expect=` marker in
`tools/suite.py` in the same commit so its checked count matches the new run;
the marker's anti-rot check fails the gate on a stale count either way.

## Acceptance

`formal/proof_memory_peaks.json` holds fresh records for both stems (this
part's measurement run); every stem with `proof_ceiling_mb(peak) is not None`
has `PROOF_MEMORY_MB[stem]` equal to that ceiling, and every stem above
6554 MB is absent from the table with the gap stated in this doc's Status.
The parent doc's Done-when — both stems elaborate to completion and no
generated proof is rejected by the `-M` ceiling — is met for the stems that
entered the table; a stem that did not fit keeps the parent doc open with the
new measured numbers.
## Status — part 1 (wide_expr), re-measured 2026-12-10

Re-measured with the full 9000 s budget under the 8 GB memslot (the earlier
1200 s stop was a tool background cap, not the proof; the run completed in
5642 s): peak 7987 MB, returncode 1 (the proof exceeds the Lean `-M 8192`
heap and does not complete). 7987 > 6554, so wide_expr does NOT fit and is
absent from PROOF_MEMORY_MB. Gap: 7987 - 6554 = 1433 MB over the per-proof
ceiling. The parent stays open. Part 2 (list_literal_index), re-measured 2026-12-10 with the full 9000 s
budget under the 8 GB memslot (completed in 4718 s): peak 5018 MB,
returncode 1 (not PROVED under -M 8192). 5018 <= 6554, so list_literal_index
FITS and PROOF_MEMORY_MB["list_literal_index"] = 6656 is set (this corrects
the parent doc's stale estimate of 6963 MB / 8704 MB ceiling). The rc=1 is
not a -M 8192 RSS rejection (5018 < 8192); if it is an elaboration gap it is
separate from this memory bug. The expect count is NOT increased: the doc
updates it only when a stem elaborates to PROVED, and this stem exits 1 under
-M 8192 (the new -M 6656 ceiling is lower, so a corpus run would need
confirming before any expect change).

Part 4 is complete: both stems measured (wide_expr 7987 gap; list_literal_index
5018 fits). The parent stays open: wide_expr did not fit and both stems exit 1
(not PROVED under -M 8192), so the parent's Done-when (elaborate to
completion) is not met.

Correction (2026-12-10, part1 doc round 6): the wide_expr figure above
measured the PRE-split text. Its run started 2026-12-10T10:23:11Z (`ran_at`
11:57:13Z minus `wall_s` 5641.98), before either Decision B split commit
(253aeeff2 10:42:13Z, 554be63ef 11:45:33Z), and the measuring tree
(110db3d1a) carries no `CHAIN_BLOCK` — so the split text has never been
measured and 7987 MB says nothing about it. `ran_at` could not catch this:
it is stamped when the record is WRITTEN, not when the text is generated.
The harness now records the text's `text_sha256` and
`test_wide_expr_record_is_fresh` compares it against the current emission
(red until the re-measurement is committed); details in
`bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.md`'s Status.
The "does NOT fit" conclusion holds for the text measured; the current text
needs its own measurement before part 1 can close.

Correction (2026-12-11, part-2 round): the `PROOF_MEMORY_MB["list_literal_index"]
= 6656` entry recorded above was REMOVED by the part-2 decision -- a refused
record cannot back a ceiling (its peak is how far Lean got before it died, not
what the proof costs), and the fresh 2026-12-11 measurement of the stem is
refused too (heartbeat timeout at step 89 of 98, peak 4813 MB, filed as
`bugs/mid/FORMAL_x86_endtoend_list_literal_index_heartbeat_timeout.md`). The stem
now falls back to `LEAN_MEMORY_MB`; the fit question ("5018 <= 6554") is moot
while every record of the stem is refused. See that doc's Status.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py` (existing; pure Python, loads
`formal/proof_memory_peaks.json` and asserts the table matches it — no Lean run)
Command: `python3 test_formal_lean_proof_memory_ceiling.py`
