# Land: should finished branch a20v-land-formal-lambda-captu land?

**Branch:** `work/a20v-land-formal-lambda-captu` (task `a20v-land-formal-lambda-captu`; its tip is also saved as `refs/archive/work/a20v-land-formal-lambda-captu`, so dropping it loses nothing).
**Age:** last commit 2026-12-12, first unlanded commit 2026-12-11; 4 commit(s) ahead of master, 21 behind it; task started 2026-12-11 06:24:07
**Original work:** a20 external worker a20v-land-formal-lambda-captu: full (LAND by merge) at 38d83298a
**Original claims:** bug:LAND-formal-lambda-capture-refusal-shadow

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
- 2026-12-12 21:19:10: conflicts with master (last commit 2026-12-12, first unlanded commit 2026-12-11; 4 commit(s) ahead of master, 21 behind it; task started 2026-12-11 06:24:07)
  Branch: work/a20v-land-formal-lambda-captu
  Conflicting files: bugs/OPEN_WORK.md
