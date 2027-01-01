# Land: should finished branch fix-proof-bug-formal-x86-endtoend-stale-peak-recor-2 land?

**Branch:** `work/fix-proof-bug-formal-x86-endtoend-stale-peak-recor-2` (task `fix-proof-bug-formal-x86-endtoend-stale-peak-recor-2`; its tip is also saved as `refs/archive/work/fix-proof-bug-formal-x86-endtoend-stale-peak-recor-2`, so dropping it loses nothing).
**Age:** last commit 2026-12-25, first unlanded commit 2026-12-25; 2 commit(s) ahead of master, 7 behind it; task started 2026-12-25 10:42:08
**Original work:** Branch work/bug-formal-x86-endtoend-stale-peak-recor-2 (a finished worker branch; original task: Fix the stale wide_recv peak record (part 2 of the FORMAL_x86_endtoend_stale_peak_records_other_stems family, since re-measured and deleted) at its ROOT CAUSE. Read
**Original claims:** bug:FORMAL_x86_endtoend_stale_peak_records_other_stems-part2

This branch holds finished work that is not on master, and nothing is landing or continuing it. Sort it out:
decide what it is worth now, then act on the decision. Use your judgment; landing is one outcome of three.

Assess first (record the findings in Status):
- Does the branch's own test still fail on master and pass on the branch? If master already passes it, the bug
  may be fixed another way.
- Does master now solve the same problem differently or better (same files rewritten, the doc's subject gone,
  the function replaced)? Then the branch is obsolete.
- Is the change still correct and wanted against today's master, or was it written for a design that moved on?
- How stale is it, and how much of it merges cleanly?

Then do ONE of:
- **LAND**: start from master, bring in the NEWEST branch named in Status (`git merge <it>`, or cherry-pick), resolve
  conflicts keeping both sides' intent, make the result coherent, run the narrow tests that cover the files
  involved plus the branch's own tests, and commit.
- **ADAPT**: land only the part that is still right, rewritten against master, and say what you left out and why.
- **DROP**: land nothing. The reason goes in the commit message that deletes this doc.
In every case, `git rm` this doc in your commit (then `python3 tools/dangling_doc_refs.py --ratchet`). If the
original bug is still open, leave its own doc alone.

## Done when

A commit exists that records the decision: the change (LAND/ADAPT) or the reason it was dropped
(DROP), and this doc is gone.

## Status
- 2026-12-25 10:45:00: conflicts with master (last commit 2026-12-25, first unlanded commit 2026-12-25; 2 commit(s) ahead of master, 7 behind it; task started 2026-12-25 10:42:08)
  Branch: work/fix-proof-bug-formal-x86-endtoend-stale-peak-recor-2
  Conflicting files: bugs/OPEN_WORK.md
- 2026-12-31: assessment finding from work/bug-gate-formal-lean-proof-memory-ceilin-2
  (the gate-formal-lean-proof-memory-ceiling lane; findings only — the
  LAND/ADAPT/DROP decision belongs to whoever takes this doc). This branch's
  subject is fixed on that branch, which supersedes it: it re-measured ALL
  FOUR records in formal/proof_memory_peaks.json against the current emitter
  on 2026-12-31 (wide_recv text be6086c0..., peak 2970 MB), removed the gate
  job's `expect=` marker with them, and deleted the part-2 bug doc (the stale
  wide_recv peak record) with the fix — its Done-when test
  `test_wide_recv_record_is_fresh` passes there.
  This branch's wide_recv record (dca94c1f..., ran_at 2026-12-25T18:07Z) is
  stale against the current emitter — the proof text moved after it was
  measured — and its bigbody_proof / list_literal_index / wide_expr records
  (e331cbeb / f8efc9ed / 369348b7, measured 2026-12-24/25) are all stale too:
  the wide_expr one is the merge base's own record, the other two predate it. Merging it onto today's master conflicts on
  formal/proof_memory_peaks.json (both sides modified), and EVERY resolution
  that keeps its records fails the freshness tests: all four of its
  text_sha256 values are stale against the current emitter. Measured: the test
  file runs 11 failures on merge base cb2cf8e1f and 30/30 OK on the fix
  branch (suite job formal-lean-proof-memory-ceiling: 2 passed, 0 failed).
  The evidence-backed outcome is DROP; if it is landed anyway, the records
  must be re-measured first (`python3 tools/measure_proof_peaks.py <stem>`,
  stem by stem, directly — the harness books its own reservation).
