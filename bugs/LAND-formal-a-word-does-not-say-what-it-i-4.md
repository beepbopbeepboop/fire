# Land: should finished branch fix-proof-bug-formal-a-word-does-not-say-what-it-i-4 land?

**Branch:** `work/fix-proof-bug-formal-a-word-does-not-say-what-it-i-4` (task `fix-proof-bug-formal-a-word-does-not-say-what-it-i-4`; its tip is also saved as `refs/archive/work/fix-proof-bug-formal-a-word-does-not-say-what-it-i-4`, so dropping it loses nothing).
**Age:** last commit 2026-12-25, first unlanded commit 2026-12-25; 2 commit(s) ahead of master, 9 behind it; task started 2026-12-25 19:42:55
**Original work:** Branch work/bug-formal-a-word-does-not-say-what-it-i-4 (a finished worker branch; original task: Fix the part-14 bug (a raise message with a formatted untyped library parameter prints an address; fixed in cb585ff74) at its ROOT CAUSE. Read the doc's S
**Original claims:** bug:FORMAL_a_word_does_not_say_what_it_is-part14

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
- 2026-12-25 19:47:07: conflicts with master (last commit 2026-12-25, first unlanded commit 2026-12-25; 2 commit(s) ahead of master, 9 behind it; task started 2026-12-25 19:42:55)
  Branch: work/fix-proof-bug-formal-a-word-does-not-say-what-it-i-4
  Conflicting files: bugs/OPEN_WORK.md
- 2026-12-27 03:56:27: conflicts with master (last commit 2026-12-27, first unlanded commit 2026-12-26; 3 commit(s) ahead of master, 30 behind it; task started 2026-12-27 02:53:58)
  Branch: work/bug-formal-a-word-does-not-say-what-it-i-4
  Conflicting files: bugs/OPEN_WORK.md
