# Land: should finished branch bug-mid-formal-x86-endtoend-memory-ceili-6 land?

**Branch:** `work/bug-mid-formal-x86-endtoend-memory-ceili-6` (task `bug-mid-formal-x86-endtoend-memory-ceili-6`; its tip is also saved as `refs/archive/work/bug-mid-formal-x86-endtoend-memory-ceili-6`, so dropping it loses nothing).
**Age:** last commit 2026-11-23, first unlanded commit 2026-11-19; 9 commit(s) ahead of master, 929 behind it; task started 2026-11-23 13:21:05
**Original work:** An earlier attempt left 8 commit(s) on branch work/bug-mid-formal-x86-endtoend-memory-ceili-5, which you start from. Read `git log master..HEAD` and `git diff master...HEAD` first. Fix the bug in bugs
**Original claims:** bug:FORMAL_x86_endtoend_memory_ceiling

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
- 2026-11-23 14:08:07: conflicts with master (last commit 2026-11-23, first unlanded commit 2026-11-19; 9 commit(s) ahead of master, 929 behind it; task started 2026-11-23 13:21:05)
  Branch: work/bug-mid-formal-x86-endtoend-memory-ceili-6
  Conflicting files: formal/x86_64_endtoend_test.py, test_formal_x86_64_endtoend_memory_ceiling.py
- 2026-12-10 23:15:57: conflicts with master (last commit 2026-12-10, first unlanded commit 2026-12-10; 4 commit(s) ahead of master, 340 behind it; task started 2026-12-10 22:46:37)
  Branch: work/bug-mid-formal-x86-endtoend-memory-ceili-6
  Conflicting files: see `git merge master`

## PARKED 2026-12-13 (owner park directive; cold-resume state)

Claim `a20al-land-mid-formal-x86-en` (24h, via `tools/control.py`; do NOT
release/renew on resume without checking the registry). Worktree
`/Users/mrs/net/chatgpt/claude/a20-a20al-land-mid-formal-x86-en`, branch
`work/a20al-land-mid-formal-x86-en`. This doc was moved from `bugs/` to
`bugs/xhard/` for the park; landing stack regenerates indexes/citations.

### Commits on this branch

- Base: `b9bd9d3c7` (master HEAD at spawn: "check: register
  formal-x86-cost-baseline; expect= while pins stale").
- `0106cfa79fa7876157deef0af3f012f89b9fcb3f` — checkpoint/merge commit
  "LAND mid-formal-x86-endtoend part2: per-path simp-macro hoist
  (adapted)", parents `b9bd9d3c7` + subject tip `f49a10e6b`. This is the
  whole accumulated work; tree was clean after it.
- Park commit (doc move/amend only): the commit immediately containing
  this section (see `git log -1` on the branch after landing).

### Subject-branch disposition: ADAPT/LAND (not DROP, not on master)

Subject `work/bug-mid-formal-x86-endtoend-memory-ceili-6` tip `f49a10e6b`
(also `refs/archive/work/bug-mid-formal-x86-endtoend-memory-ceili-6`):
4 commits ahead of master, all `+` in `git cherry master <subject>`
(1818e01a0, 116395768, caa3cfa6d, f49a10e6b) — NOT patch-equivalent to
anything on master; no other branch carries `_step_simp` (checked
ceili-7/8/9 and land-ceil-6/9: no macro). Net subject change: in the
split form (`chain_block` set), each `x86_exec_go_exit_step` side
condition cites a per-path Lean macro (`x86_simp<n>`, one per distinct
definition tuple, `_path_simp_defs`/`_step_simp` in
`formal/x86_64_endtoend_test.py`); unsplit form unchanged. New
regression test in `test_formal_x86_endtoend_split_chain.py`; pins in
`test_formal_x86_endtoend_hval_cost_baseline.py`; deletes the hoist doc
(part4-part1-part2).

Merge into this branch was clean except one rename/delete conflict:
master had moved the hoist doc from `bugs/` to `bugs/mid/` (76a616b42),
subject deleted the root path. Resolved by accepting deletion at the
`bugs/mid/` location (`git rm`), per subject intent.

### Adaptations in 0106cfa79 (vs subject tip)

1. `wide_expr` chars pin 423107 -> **423108** (measured on today's
   master; subject base was 525225, master emitter measures 525226,
   the known one-char hand drift). Pin comment updated likewise.
   All other wide pins match subject/master (incl. `x86_eff_addr`
   1075 -> 190).
2. `tools/suite.py` `formal-x86-cost-baseline` `expect=` prose +
   registration comment updated: wide stem now corrected here (423108);
   marker remains only for the `list_literal_index` pin (308161 vs
   measured 308162), left to sibling branch
   `work/a20s2-formal-x86-endtoend-cos` (`ffa40e5fb`) per that doc's own
   sequencing ("if CHAIN_BLOCK/wide changes first, this doc owns only
   the list half"). Do not re-fix the list pin here; when a20s2 lands,
   drop the marker in its carrying commit and keep wide pin at 423108
   (a20s2's 525226 wide value is superseded by this hoist).
3. Citations of deleted hoist doc rewritten to prose in 6 sibling docs
   (hard part4-part1-part1-part1, part4-part1-part3-part1,
   part4-part1-part3-part2 [x2 incl. decision-tree step 1 now keyed to
   `_step_simp` in the emitter], bugs/ part3-part2-part1 [x2],
   part3-part2-part2) and SPLIT annotation "(landed, deleted
   2026-12-12)" in `bugs/hard/...part4-part1.md`. Bare "(deleted)"
   citations in `bugs/mid/...part1-part1-part1-part1.md` lines 4/60
   needed no change (bare walk skips deleted-convention lines).
4. `bugs/OPEN_WORK.md` formal index hand-edited 53 -> 52 docs (row
   removed, counts adjusted). A full `formal_doc_index.py --write`
   regen was tried and reverted: it pulled in transient live-claim
   churn from other lanes (18 claimed vs master's 3). Landing stack
   regenerates anyway; do not redo the regen blindly.

### Measured evidence (all before the park, on merged tree)

- `python3 tools/memslot.py --gb 8 --label a20al-land-mid-formal-x86-en
  -- python3 test_formal_x86_endtoend_split_chain.py`:
  **4 tests OK** in 218 s, memcap peak **1.7 GB** (Lean elaboration at
  `chain_block` 2 and 16 on `ifonly`, incl. new macro regression test).
  This is the hoist doc's named Done-when test.
- `python3 -m unittest ...TestCostBaseline.test_wide_expr`: **OK**
  (pins 423108/190 etc. match measured text).
- Full `test_formal_x86_endtoend_hval_cost_baseline.py`: 1 of 2 —
  only `list_literal_index` chars 308161 vs 308162 (pre-existing,
  sibling a20s2's scope; expected and documented above).
- `python3 tools/dangling_doc_refs.py --ratchet`: **clean** (exit 0,
  540 prefixed / 90 bare, all at/below baseline).
- **UNVERIFIED at park:** `tools/suite.py formal-x86-cost-baseline
  suite-self-test` under memslot 8 — background run was cancelled by
  the 2026-12-13 server restart/park before reporting. Resume must
  rerun it (expect: cost-baseline EXPECTED via updated marker,
  suite-self-test PASS; watch formal-index check vs live registry).

### Remaining steps on resume (in order)

1. Rerun the unverified suite jobs above (memslot 8). If
   suite-self-test flags the hand-edited OPEN_WORK index against the
   live claim registry, regenerate via `tools/formal_doc_index.py
   --write` only if the diff is confined to this doc's row/counts, or
   note it for the landing stack — do not absorb other lanes' churn.
2. Integrator-owned, do NOT run as a light worker:
   `python3 tools/memslot.py --gb 8 --minutes 150 --label wide-expr-split
   -- python3 tools/measure_proof_peaks.py wide_expr` (alone). The
   post-hoist `wide_expr` peak is still unmeasured (record on master
   is the stale pre-split 7987 MB, no `text_sha256`); landing this
   hoist does not claim a fit. Fit/gap entry into `PROOF_MEMORY_MB`
   belongs to the part3 sibling docs, which are NOT-READY pending
   that measurement. If the fresh peak still misses 6554 MB, the
   next reduction is the `CHAIN_BLOCK` 16 -> 8 doc
   (`...part4-part1-part3-part2-part2`), not more macro work.
3. Delete THIS doc in a follow-up commit (original `bugs/` location
   was the pre-park path; it is now parked at `bugs/xhard/...` — on
   resume, if the integrator lands branch `0106cfa79` + park commit
   as-is, this xhard doc is the deletion receipt; the LAND decision
   is ADAPT above). No citations of this LAND doc exist anywhere
   (grepped tree-wide 2026-12-12).
4. No stdlib run owed: no compiled-path files touched (formal emitter,
   its tests, docs, suite prose only).

### Blockers / caveats

- None blocking the checkpoint commit. Open risks are integrator-side:
  (a) a20s2 landing order vs the wide pin (see adaptation 2);
  (b) suite-self-test unverified (above); (c) formal index claimed
  counts are transient registry state, regenerated at landing.
