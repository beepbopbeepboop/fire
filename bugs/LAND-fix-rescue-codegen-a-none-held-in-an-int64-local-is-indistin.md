# Land: should finished branch fix-rescue-codegen-a-none-held-in-an-int64-local-is-indistin land?

**Branch:** `work/fix-rescue-codegen-a-none-held-in-an-int64-local-is-indistin` (task `fix-rescue-codegen-a-none-held-in-an-int64-local-is-indistin`; its tip is also saved as `refs/archive/work/fix-rescue-codegen-a-none-held-in-an-int64-local-is-indistin`, so dropping it loses nothing).
**Age:** last commit 2026-12-09, first unlanded commit 2026-12-09; 1 commit(s) ahead of master, 0 behind it; task started 2026-12-09 08:36:52
**Original work:** You are RESCUING work a dead attempt left behind: branch work/bug-codegen-a-none-held-in-an-int64-loca-3679 carries 7 commit(s) master does not (its worktree was /Users/mrs/net/chatgpt/claude/work-378
**Original claims:** bug:CODEGEN_a_none_held_in_an_int64_local_is_indistinguishable_from_zero_in_memb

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
- 2026-12-09 08:45:54: worker says PARTIAL, not DONE, and no bug doc is left to continue it on (last commit 2026-12-09, first unlanded commit 2026-12-09; 1 commit(s) ahead of master, 0 behind it; task started 2026-12-09 08:36:52)
  Branch: work/fix-rescue-codegen-a-none-held-in-an-int64-local-is-indistin
- 2026-12-10 18:25:41: worker says nothing, not DONE, and no bug doc is left to continue it on (last commit 2026-11-15, first unlanded commit 2026-11-01; 7 commit(s) ahead of master, 7720 behind it; task started 2026-12-10 18:25:08)
  Branch: work/fix-rescue-codegen-a-none-held-in-an-int64-local-is-indistin
- 2026-12-11 04:49:37: worker says nothing, not DONE, and no bug doc is left to continue it on (last commit 2026-11-15, first unlanded commit 2026-11-01; 7 commit(s) ahead of master, 8286 behind it; task started 2026-12-11 04:49:12)
  Branch: work/fix-rescue-codegen-a-none-held-in-an-int64-local-is-indistin
- 2026-12-11 06:31:20: worker says PARTIAL, not DONE, and no bug doc is left to continue it on (last commit 2026-12-11, first unlanded commit 2026-12-11; 1 commit(s) ahead of master, 15 behind it; task started 2026-12-11 05:21:19)
  Branch: work/fix-rescue-codegen-a-none-held-in-an-int64-local-is-indistin
