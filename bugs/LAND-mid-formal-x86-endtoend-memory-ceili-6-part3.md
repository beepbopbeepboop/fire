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
- 2026-12-14 (lane a20n254, branch
  `work/a20n254-land-mid-formal-x86-endtoend-m`, base `851aa53c4`;
  master at check `22fc848d3`): `CONTROL-STATUS: PARTIAL` — blocked,
  parts 1 and 2 both unlanded, so neither doc may be deleted yet.
  Ancestor check holds: `e9c9f0b47`, `09a274305`, `4054a59d8` (and
  `0106cfa79`, `f49a10e6b`) are ancestors of both this branch's HEAD
  and master; the master delta since HEAD is three GPU files only
  (`e98038077` / `22fc848d3`), no overlap with this family. Both
  preconditions are red on HEAD and on master's tree: part 1 —
  `_step_simp` still defined (line 4339, with `simp_macros` /
  `macros_at` and the splice) and `_path_simp_defs` still defined
  twice (lines 2583 and 2596); part 2 — the stale 423108 / 308161
  comment still stands above the `formal-x86-cost-baseline`
  registration in `tools/suite.py` and its peak row still reads
  0.10 GB. Quick tests under memslot gb8: the cost-baseline driver
  passed (2 tests in 1.722 s, peak 0.2 GB — pins current, only the
  registry text stale); the predecessor macro test in the
  split-chain suite failed 1 test (peak 0.1 GB), exactly the red
  part 1 replaces. Ratchet before-capture (`.tmp/ratchet-ceili6-before.txt`,
  memslot gb8, peak 0.1 GB): exit 1, 39 files over baseline (41 at
  filing), the original doc's own row present (2 over baseline 0),
  no row naming this stem and no file citing this doc; tree-wide
  stem grep finds only the four LAND docs of this family and no
  `bugs/OPEN_WORK.md` row. Parts 1-2 are separate claimed docs and
  not this lane's scope: branch
  `work/a20n252-land-mid-formal-x86-endtoend-m` already carries the
  part-2 suite edit in flight (its comment records a fresh 0.2 GB
  measurement), so duplicating it here would only collide.
  Exact next step: once the part 1 and part 2 commits are on
  master and their docs deleted with them, re-verify both greps
  print nothing, rerun the before-capture, then the single
  `git rm` commit for the original doc and this doc naming
  `09a274305`, `e9c9f0b47`, `4054a59d8` and the part 1/2 commits,
  and the after-diff (only the original doc's row gone, no new
  row); the `wide_expr` measurement and `suite-self-test` stay
  with their owning docs named in Goal above.
- 2026-12-14 (lane a20n256, branch
  `work/a20n256-land-mid-formal-x86-endtoend-m`, base `82f989d28`;
  master at check `bc0cf6c9b`): `CONTROL-STATUS: PARTIAL` — part 2
  landed during this round, part 1 still unlanded, so neither the
  original doc nor this doc may be deleted yet. Part 2: lane commit
  `e4fa19845` via land commit `70947a9e4` is now an ancestor of
  master; master's `tools/suite.py` has no 423108/308161 claim and
  its `formal-x86-cost-baseline` row reads 0.2 GB (617), the part-2
  doc is deleted on master, and the original doc's SPLIT line now
  lists only parts 1 and 3. Part 1: still red on master's
  `formal/x86_64_endtoend_test.py` (`_step_simp` at 4339,
  `_path_simp_defs` at 2583 and 2596); sibling branch
  `work/a20n255-land-mid-formal-x86-endtoend-m` tip `22fc848d3` has
  no commits ahead of master and its worktree is dirty on that file
  and `test_formal_x86_endtoend_split_chain.py` — in flight, not
  duplicated here. Ancestors `e9c9f0b47` / `09a274305` /
  `4054a59d8` still hold on master. Ratchet before-capture
  (`.tmp/ratchet-ceili6-before.txt`, memslot gb8): exit 1, 39 files
  over baseline, original doc's row present (2 over baseline 0), no
  row naming this stem, no `bugs/OPEN_WORK.md` row on master.
  Exact next step: once part 1 lands on master and its doc is
  deleted with it, re-verify both greps print nothing, rerun the
  before-capture, then the single `git rm` commit for the original
  doc and this doc naming `09a274305`, `e9c9f0b47`, `4054a59d8`,
  `e4fa19845`/`70947a9e4` and the part-1 commits, and the
  after-diff; the `wide_expr` measurement and `suite-self-test`
  stay with their owning docs named in Goal above.
