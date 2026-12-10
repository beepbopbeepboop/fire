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
ceiling. The parent stays open. Part 2 (list_literal_index) is not yet
re-measured.

## Done when

Test: `test_formal_lean_proof_memory_ceiling.py` (existing; pure Python, loads
`formal/proof_memory_peaks.json` and asserts the table matches it — no Lean run)
Command: `python3 test_formal_lean_proof_memory_ceiling.py`
