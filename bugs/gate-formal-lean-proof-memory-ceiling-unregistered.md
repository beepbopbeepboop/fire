# Gate: test_formal_lean_proof_memory_ceiling.py is registered in no suite job

**Area:** suite registry (`tools/suite.py`). First filed by the part-7 rescue
round (task fix-rescue-formal-x86-endtoend-memory-ceiling-over8gb-part-7) at
master f37eddd12, 2026-12-23; that branch was dropped without carrying the
finding (LAND doc decision 62ea12a39), and this doc re-files it (task
bug-mid-land-fix-rescue-formal-x86-endto, 2026-12-24, re-verified against
master).
**Two states:** this doc exists = the gap is open and this is the work. Delete
it when the file is registered and a gate job runs it.

## Symptom

`test_formal_lean_proof_memory_ceiling.py` (27 tests) is red on master -- and
NO gate job runs the file:

- No `test(...)` registration in `tools/suite.py` names it: grepping the
  registry for `test_formal_lean_proof_memory_ceiling` / `memory_ceiling` /
  `proof_memory` finds nothing (0 mentions in master's registry, re-verified
  2026-12-24), and `python3 tools/suite.py --list` has no row for it.
- It was NEVER registered: `git log master -S
  'test_formal_lean_proof_memory_ceiling' -- tools/suite.py` is empty
  (re-verified 2026-12-24).
- The nearby `formal-x86-endtoend` job (`formal/x86_64_endtoend_test.py`)
  uses `PROOF_MEMORY_MB` for its `-M` ceilings but does NOT check record
  freshness (no `text_sha256` comparison in that file), so it cannot see
  this either.

Consequence, measured twice: the three x86 stem records re-measured on
2026-12-23 went stale again within ~100 commits (formal-runtime/codegen
churn; the part-7 round measured 98 at f37eddd12, and they are still stale at
master tip -- fingerprints in
bugs/mid/FORMAL_x86_endtoend_stale_peak_records_other_stems.md) and nothing
noticed -- the gate stayed green the whole time, because the only check that
sees record staleness runs in no job. The staleness was found only by a
hand-run of the file. Then the bigbody record's re-measure (49e19e3a9) moved
its peak past the fit line and broke the table/policy agreement -- three more
failures, unseen by the gate for the same reason (that bug is owned by the doc
filed on master at 9312d0037). This is the failure mode CLAUDE.md names: "A
declared red and an unrun red are different failures, and the second is
worse."

Failure count, re-measured at this doc's re-filing (re-measure again at
registration time; master moves): 11 of 27 at a4427f7ee (2026-12-24, memslot
gb8, 6.5 s, peak 0.2 GB -- all four records stale); 13 of 27 at master
2026-12-24 (the x86 staleness ten, plus the bigbody table/policy trio -- the
bigbody record itself is fresh there).

## Expected

The file is cheap and self-contained: 6.5 s wall, 0.2 GB measured peak
(whole-file run under memslot gb8, 2026-12-24; the part-7 round measured
5-11 s / 0.3 GB), and it starts NO Lean process (the mechanism tests
monkeypatch `run_lean` off; the freshness tests run clang image-builds to
regenerate the proof texts only). It is the ONLY check of proof-record
freshness in the tree. It belongs in the registry like every other regression
test.

## Next step (exact)

Register the file in `tools/suite.py` as a `test(...)` row (measured memclass:
the 0.2-0.3 GB peak is `tiny`), in a bucket that fits its subject (the formal
/ x86-endtoend neighborhood -- the registration round picks per the bucket's
subject; every registered test must be in a bucket unless `dep=True`).

The decision the registration round owns -- the file is RED at the tip (count
above; re-measure at registration time), so per the cost policy one of:

- `expect='<N> of 27: <why> (bugs/mid/FORMAL_x86_endtoend_stale_peak_records_other_stems.md)'`
  -- the prescribed marker for a CHEAP known failure. Its anti-rot is the
  point: when the re-measure lands and the file passes, the
  marker-starts-passing FAILURE forces the marker out in that same commit.
  The count and the why must be re-measured at registration: the marker's
  leading count is checked against the run, and it differs between trees (11
  vs 13 above). If the bigbody table/policy trio is still red at registration,
  the why must name it too (the 9312d0037 doc owns that decision).
- or `disabled='bugs/mid/FORMAL_x86_endtoend_stale_peak_records_other_stems.md'`
  if the owner decides the red is not worth a gate slot until the re-measure
  lands. Not recommended at ~6 s / 0.2 GB: the cost policy reserves
  `disabled=` for expensive jobs.

Registration does not fix the staleness -- the re-measure round (the other
doc's Next step) is what turns the file green. Registration is what keeps it
honest afterwards: a future emitter change that re-stales a record fails a
gate job instead of going unnoticed.

## Done when

`python3 tools/suite.py --list` shows `formal-lean-proof-memory-ceiling` (in
`check`, `proofs` and `x86`), and `python3 test_suite.py`'s
`test_formal_lean_proof_memory_ceiling_is_registered_to_run` passes: the
registered job names `test_formal_lean_proof_memory_ceiling.py`, is reachable
from `gate`, is sized `tiny` from its measured 0.3 GB peak, and carries the
`expect=` marker whose leading count matches the run's failure count (14 of 27
at registration). This doc is deleted in the commit where that test passes.

## Status

2026-12-23: first filed by the part-7 rescue round. Not fixed there: that
task's rules forbid registering anything in `tools/suite.py` unless the task
says so, and the marker decision (expect= count vs disabled=) is the owner's
at registration time.

2026-12-24: the part-7 branch was dropped (LAND doc decision, commit
62ea12a39) without this finding being carried; re-examination of that DROP
found it was not on master, and this doc re-files it (task
bug-mid-land-fix-rescue-formal-x86-endto). Re-verified against master: still
unregistered (registry grep, `--list` and `git log -S` all empty), still the
only freshness check in the tree. Failure count re-measured at a4427f7ee: 11
of 27, 6.5 s, peak 0.2 GB, under memslot gb8.