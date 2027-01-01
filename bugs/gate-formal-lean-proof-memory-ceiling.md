# Gate: formal-lean-proof-memory-ceiling is red on master

**Job:** `formal-lean-proof-memory-ceiling`. Filed by the full gate at `a56dd04ebc`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py formal-lean-proof-memory-ceiling`), then fix the cause.

## Gate ledger

- **Last known working:** none recorded (no earlier full-gate run covered this job)
- **First known not working:** not bisected: the run at 7cdd4690ab did not report this job green (it did not run there), so there is no last_good to bisect from
- **Seen red in the full gate at:** `b4c2a5d62a` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-b4c2a5d6.log`)
- **No marker:** the ledger wrote no `disabled=` argument naming this doc for `formal-lean-proof-memory-ceiling` (its registration already carries an `expect=`/`disabled=` marker somebody wrote, which the ledger does not overwrite), so there is no switch to remove: the gate RUNS this job and it fails. Fix the cause (if that existing marker is the switch, it is what has to change), make the job pass, and delete this doc in the same commit.

## Status

- 2026-12-31 (ADAPT landing of `work/bug-gate-formal-lean-proof-memory-ceilin-2`;
  the LAND doc is deleted by that landing with the decision recorded in its
  commit): measured master BEFORE the landing —
  `python3 test_formal_lean_proof_memory_ceiling.py` ran 30 cases with 7
  failures (bigbody_proof 1, list_literal_index 3, wide_recv 1, census 2), and
  the job's `expect=` marker ("3 of 28") disagreed with the run, so the gate
  reports the marker itself as a failure on top of the red. The branch
  re-measured all four records on 2026-12-31 and removed the marker with them.
  **What landed:** `wide_recv` + `list_literal_index` as the branch's
  harness-measured records (text_sha256 `be6086c0...` / `38152e9a...`, verified
  equal to the CURRENT emitter's text on this tree; peaks 2970/2662 MB both
  derive the table's existing 6144 entry, so `PROOF_MEMORY_MB` is unchanged);
  `wide_expr` was already fresh on master (62073dd65). The marker now states
  the one remaining failure ("1 of 30") and the `test_suite.py` census entry
  moved 6 -> 1 with it (that drift was the expect-count check's failure in
  `bugs/gate-suite-self-test.md`'s list; it now passes). **What remains — the
  whole of it:** `bigbody_proof`'s record is stale. The current emitter
  produces text `47eb44ef...`: the `key_text.note()` numeric-index guard
  (63faf38d6, 9feaef60b, both landed 2026-12-31) moved the text AFTER the
  branch's 16:04:55Z re-measure recorded `4281e724...`, so the branch record
  is one emitter generation stale and was NOT landed (hand-stamping the new
  sha onto an unmeasured peak is what the record's `text_sha256` exists to
  prevent). The record needs a measured re-run ON THE LANDING TREE:

      python3 tools/measure_proof_peaks.py bigbody_proof

  run DIRECTLY, not inside a `tools/memslot.py --gb ...` wrapper (the harness
  books its own reservation; an enclosing wrapper puts memcap's 20-minute
  default on the whole tree and kills the run mid-elaboration — see the
  harness docstring). Cost estimate from the committed 2026-12-25 record:
  peak 7373 MB, wall 206 s under `-M 8192`, lean 4.32.2 (pinned by
  `./lean-toolchain`). A light worker does not run Lean proofs, so the run is
  the integrator's/heavy lane's. When the measured record lands: confirm the
  file is 30/30, remove the `expect=` marker AND the `test_suite.py` census
  entry together (an expect= that passes is reported as a FAILURE), and delete
  this doc in that same commit.
