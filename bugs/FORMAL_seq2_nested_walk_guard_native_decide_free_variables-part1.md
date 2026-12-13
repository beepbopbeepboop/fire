# FORMAL: register the seq2 nested-merge witness in the suite registry

Part 1 of 3 of the replan of
`bugs/hard/FORMAL_seq2_nested_walk_guard_native_decide_free_variables.md`
(see its SPLIT line). This part is independent of the other two: it changes
only the registry, not the generator.

## Goal

`TestTheNestedMergeWalkTypechecks` (in `test_formal_eval_eq_mojo_bridge.py`)
is the kernel witness that the seq2 nested-merge walk typechecks, and it is
green on the current tree (verified 2026-12-11 and again 2026-12-12: both of
its tests OK, peak 4.1 GB, ~96 s, content-cached on replay). It is NOT
registered in `tools/suite.py`, so no gate job can observe it going red.
The original doc names this registration as part of closing it. Register it
so a regression in the dead-guard closer shows up at the gate.

## Acceptance

- `tools/suite.py` has one job for `TestTheNestedMergeWalkTypechecks`,
  placed in the bucket that already holds the other formal Lean
  host-module rows (the `proofs` bucket; check how `formal-x86-endtoend`
  and the bridge rows are bucketed and follow that).
- Its `mem=` class is chosen from the MEASURED peak of its run (4.1 GB on
  2026-12-11/12, so the class must be at least `small`, 8 GB; state the
  measurement in the registration comment). A class over 4 GB needs a
  `memwhy` line pointing at `doc/POLICY_memory_over_4gb.md`.
- The job depends on `prooflib` (the `deps` mechanism used by the other
  proof-checking rows), so the library is built once before the fan-out.
- It is NOT marked `expect=` or `disabled=`: it is green. A marker on a
  green test would be a rot risk, and `disabled=` would hide the witness.
- Nothing else in `tools/suite.py` changes.

## Done when

`python3 test_suite.py` passes (the registry self-test: the bucket
checks, the `dep=`/bucket rule, and the memclass checks). That file is the
cheap proof that the new row is well-formed and in a bucket. The job's own
Lean run is the integrator's, not this part's.

Run it as a worker:
`python3 test_suite.py` (no Lean, a few seconds). Do not run the bucket
the row lands in; that is the gate.
