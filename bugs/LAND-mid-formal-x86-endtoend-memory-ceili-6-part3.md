# LAND mid-formal-x86-endtoend-memory-ceili-6: close out and delete the LAND doc once parts 1-2 land

Part 3 of `bugs/hard/LAND-mid-formal-x86-endtoend-memory-ceili-6.md`
(see its SPLIT line). This is the LAND doc's own "Done when" (a commit
records the LAND/ADAPT/DROP decision and the doc is gone), rescoped to
what is still true after the subject work landed on master. It runs
**last**: after parts 1 and 2 of this SPLIT have landed (and their docs
been deleted with their fixes), because parts 1-2 cite the original doc
and deleting it earlier would strand those citations.

## Goal

Record the decision and delete `bugs/hard/LAND-mid-formal-x86-endtoend-memory-ceili-6.md`
in one commit, once its remaining corrections are on master:

- The subject code is already landed: the hsimp hoist (`e9c9f0b47`) reached
  master via the stack merge `09a274305`, and the cost pins were restored
  to its text by `4054a59d8` (wide 408831 / 194, list 308162) — so there is
  nothing left to LAND or ADAPT in code. The dead macro half of the subject
  is removed by part 1 of this SPLIT; the stale registry text is corrected
  by part 2.
- Explicitly NOT part of this closure, already owned elsewhere and not to
  be started here: the fresh `wide_expr` peak measurement
  (`bugs/mid/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1-part1-part1-part1.md`)
  and its `PROOF_MEMORY_MB` fit/gap entry (part-3 siblings of that family),
  and `suite-self-test` (registry `disabled=` on
  `bugs/gate-suite-self-test.md`; the LAND doc's earlier 60-minute direct
  run was killed by memcap with no verdict under machine pressure — that
  job's re-enabling is that doc's work, and must not gate this deletion).

## Acceptance

- Preconditions, checked first: part 1 landed (`grep -n "_step_simp"
  formal/x86_64_endtoend_test.py` prints nothing) and part 2 landed (no
  423108/308161 claim above the `formal-x86-cost-baseline` registration in
  `tools/suite.py`). If either is red, stop and finish
  `CONTROL-STATUS: PARTIAL` naming the unlanded part.
- Before deleting, capture the ratchet verdict to `.tmp/`:
  `python3 tools/dangling_doc_refs.py --ratchet > .tmp/ratchet-ceili6-before.txt`
  (it is red tree-wide on other lanes at filing — 41 files over baseline,
  none of them citing this doc; this doc's own row is that it cites 2
  deleted docs at baseline 0). Also grep tree-wide for this doc's stem:
  at filing the only hits are the doc itself (and the replan task file,
  which is not a citation), there is no `bugs/OPEN_WORK.md` row for it,
  and no other file cites it. Re-verify at execution; do not regenerate
  `bugs/OPEN_WORK.md` (the LAND doc records why a blind regen absorbs
  other lanes' claim churn).
- `git rm bugs/hard/LAND-mid-formal-x86-endtoend-memory-ceili-6.md` and
  this part's own doc in the same commit, whose message records the
  decision in one line — ADAPT, already landed — naming `09a274305`,
  `e9c9f0b47`, `4054a59d8` and the part 1/2 commits, and stating that the
  measurement and `suite-self-test` stay with their owning docs above.
- After: rerun the ratchet to `.tmp/ratchet-ceili6-after.txt` and diff
  the failure sets. Done requires: no failure row names this doc's stem,
  no new over-baseline row appeared, and the original doc's own
  over-baseline row is gone. A red ratchet whose rows are identical to
  the before-capture apart from that removal is the pre-existing
  other-lane state, recorded in the commit message — it does not block
  this deletion. `git rm` of a doc that fails instead on citing files
  named in the after-capture is a stop-and-PARTIAL.

## Done when

Test: `tools/dangling_doc_refs.py --ratchet` (the `doc-refs` job's own
driver, `tools/suite.py:2514`; a tree walk over `.md` citations, seconds,
no Lean and no compile).
Command: `python3 tools/memslot.py --gb 8 --label land-ceili6-closure -- python3 tools/dangling_doc_refs.py --ratchet`

Interpretation, exactly: exit 0 is done. Exit 1 is also done when the
before/after diff in Acceptance shows only the removal of the original
doc's own row and zero rows naming this stem (the tree-wide red at filing
is other lanes' citations, measured 2026-12-13: exit 1, 41 files over
baseline). Any row naming `LAND-mid-formal-x86-endtoend-memory-ceili-6`,
or any new row the deletion created, is not done.

## Status

- Filed 2026-12-13 by the replan of
  `bugs/hard/LAND-mid-formal-x86-endtoend-memory-ceili-6.md`. Not started;
  gated on parts 1 and 2 of this SPLIT.
- Verified at filing (2026-12-13, this tree): subject ancestry holds
  (`0106cfa79` is a master ancestor via `09a274305`); `_step_simp` present
  but uncalled (part 1's scope); suite comment stale (part 2's scope);
  tree-wide grep for the stem finds no citations outside the doc itself,
  no `bugs/OPEN_WORK.md` row; `--ratchet` exits 1 with 41 over-baseline
  files, including this doc's own row (2 citations of deleted docs,
  baseline 0) and no row citing this doc.
- Exact next step: land parts 1-2, then run the before-capture, the
  `git rm` commit, and the after-diff above.
