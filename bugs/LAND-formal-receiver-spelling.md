# Land: should finished branch fix-gate-formal-receiver-spelling land?

**Branch:** `work/fix-gate-formal-receiver-spelling` (task `fix-gate-formal-receiver-spelling`; its tip is also saved as `refs/archive/work/fix-gate-formal-receiver-spelling`, so dropping it loses nothing).
**Age:** last commit 2026-12-11, first unlanded commit 2026-12-11; 1 commit(s) ahead of master, 15 behind it; task started 2026-12-11 21:04:55
**Original work:** The full gate (6ecdfabe) is red on master in job `formal-receiver-spelling`. Last working commit: 02ba526ceb. First not working: a1fcbd1a1f. Read the failing output in /Users/mrs/net/chatgpt/claude/wo
**Original claims:** gate:formal-receiver-spelling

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
- 2026-12-11 21:41:18: conflicts with master (last commit 2026-12-11, first unlanded commit 2026-12-11; 1 commit(s) ahead of master, 15 behind it; task started 2026-12-11 21:04:55)
  Branch: work/fix-gate-formal-receiver-spelling
  Conflicting files: mojo/backend_gimple/emit_methods.py
- 2026-12-11 22:02:01: conflicts with master (last commit 2026-12-11, first unlanded commit 2026-12-11; 1 commit(s) ahead of master, 1 behind it; task started 2026-12-11 21:50:01)
  Branch: work/bug-land-formal-receiver-spelling
  Conflicting files: runtime/fire_runtime.c, runtime/fire_runtime.h
