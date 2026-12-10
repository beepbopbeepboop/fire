# Land: should finished branch bug-formal-receiver-position land?

**Branch:** `work/bug-formal-receiver-position` (task `bug-formal-receiver-position`; its tip is also saved as `refs/archive/work/bug-formal-receiver-position`, so dropping it loses nothing).
**Age:** last commit 2026-12-08, first unlanded commit 2026-12-08; 1 commit(s) ahead of master, 2 behind it; task started 2026-12-08 16:11:20
**Original work:** Fix the FORMAL receiver-position bug (a list subscript lowered to the count/first field instead of the element, so `bs[0].get()` segfaults) at its ROOT CAUSE. Read the doc's Status/next step first; it may already be fixed on master (then delete the doc with a pinning test, or report). QUICK 
**Original claims:** bug:FORMAL_receiver_position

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
- 2026-12-08 16:20:01: conflicts with master (last commit 2026-12-08, first unlanded commit 2026-12-08; 1 commit(s) ahead of master, 2 behind it; task started 2026-12-08 16:11:20)
  Branch: work/bug-formal-receiver-position
  Conflicting files: bugs/OPEN_WORK.md
- 2026-12-08 23:10:20: conflicts with master (last commit 2026-12-08, first unlanded commit 2026-12-08; 1 commit(s) ahead of master, 16 behind it; task started 2026-12-08 19:03:42)
  Branch: work/bug-land-formal-receiver-position
  Conflicting files: bugs/OPEN_WORK.md
