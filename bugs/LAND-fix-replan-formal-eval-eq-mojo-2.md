# Land: should finished branch fix-proof-bug-land-fix-replan-formal-eval-eq-mojo-2 land?

**Branch:** `work/fix-proof-bug-land-fix-replan-formal-eval-eq-mojo-2` (task `fix-proof-bug-land-fix-replan-formal-eval-eq-mojo-2`; its tip is also saved as `refs/archive/work/fix-proof-bug-land-fix-replan-formal-eval-eq-mojo-2`, so dropping it loses nothing).
**Age:** last commit 2026-12-12, first unlanded commit 2026-12-12; 6 commit(s) ahead of master, 42 behind it; task started 2026-12-12 15:05:01
**Original work:** Branch work/bug-land-fix-replan-formal-eval-eq-mojo (a finished worker branch; original task: An earlier attempt left 5 commit(s) on branch work/fix-proof-bug-land-fix-replan-formal-eval-eq-mojo, whic
**Original claims:** bug:LAND-fix-replan-formal-eval-eq-mojo-bridge-red-on-head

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
- 2026-12-12 15:36:47: conflicts with master (last commit 2026-12-12, first unlanded commit 2026-12-12; 6 commit(s) ahead of master, 42 behind it; task started 2026-12-12 15:05:01)
  Branch: work/fix-proof-bug-land-fix-replan-formal-eval-eq-mojo-2
  Conflicting files: bugs/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part3-part1-part1.md, bugs/OPEN_WORK.md, bugs/hard/FORMAL_eval_eq_mojo_bridge_red_on_head-part2-part2-part2-part1.md
