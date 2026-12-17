# Land: should finished branch fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi land?

**Branch:** `work/fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi` (task `fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi`; its tip is also saved as `refs/archive/work/fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi`, so dropping it loses nothing).
**Age:** last commit 2026-12-10, first unlanded commit 2026-12-10; 1 commit(s) ahead of master, 3103 behind it; task started 2026-12-14 16:06:35
**Original work:** You are RESCUING work a dead attempt left behind: branch work/bug-codegen-bytes-split-no-sep-crashes-a carries 1 commit(s) master does not (its worktree was /Users/mrs/net/chatgpt/claude/work-9399). I
**Original claims:** bug:CODEGEN_bytes_split_no_sep_crashes_after_first_piece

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
- 2026-12-14 16:07:28: worker says nothing, not DONE, and no bug doc is left to continue it on (last commit 2026-12-10, first unlanded commit 2026-12-10; 1 commit(s) ahead of master, 3103 behind it; task started 2026-12-14 16:06:35)
  Branch: work/fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi
- 2026-12-14 19:22:29: worker says nothing, not DONE, and no bug doc is left to continue it on (last commit 2026-12-10, first unlanded commit 2026-12-10; 1 commit(s) ahead of master, 3165 behind it; task started 2026-12-14 19:21:29)
  Branch: work/fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi
- 2026-12-17 10:55:11: worker says nothing, not DONE, and no bug doc is left to continue it on (last commit 2026-12-10, first unlanded commit 2026-12-10; 1 commit(s) ahead of master, 4425 behind it; task started 2026-12-17 10:54:49)
  Branch: work/fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi
- 2026-12-17 11:59:25: worker says nothing, not DONE, and no bug doc is left to continue it on (last commit 2026-12-10, first unlanded commit 2026-12-10; 1 commit(s) ahead of master, 4437 behind it; task started 2026-12-17 11:59:04)
  Branch: work/fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi
- 2026-12-17 12:37:23: worker says nothing, not DONE, and no bug doc is left to continue it on (last commit 2026-12-10, first unlanded commit 2026-12-10; 1 commit(s) ahead of master, 4440 behind it; task started 2026-12-17 12:37:07)
  Branch: work/fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi
- 2026-12-17 13:34:20: worker says nothing, not DONE, and no bug doc is left to continue it on (last commit 2026-12-10, first unlanded commit 2026-12-10; 1 commit(s) ahead of master, 4468 behind it; task started 2026-12-17 13:34:05)
  Branch: work/fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi
- 2026-12-17 13:56:50: worker says nothing, not DONE, and no bug doc is left to continue it on (last commit 2026-12-10, first unlanded commit 2026-12-10; 1 commit(s) ahead of master, 4470 behind it; task started 2026-12-17 13:56:39)
  Branch: work/fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi
- 2026-12-17 14:23:00: worker says nothing, not DONE, and no bug doc is left to continue it on (last commit 2026-12-10, first unlanded commit 2026-12-10; 1 commit(s) ahead of master, 4473 behind it; task started 2026-12-17 14:22:51)
  Branch: work/fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi
- 2026-12-17 14:48:16: worker says nothing, not DONE, and no bug doc is left to continue it on (last commit 2026-12-10, first unlanded commit 2026-12-10; 1 commit(s) ahead of master, 4474 behind it; task started 2026-12-17 14:48:07)
  Branch: work/fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi
- 2026-12-17 15:08:11: worker says nothing, not DONE, and no bug doc is left to continue it on (last commit 2026-12-10, first unlanded commit 2026-12-10; 1 commit(s) ahead of master, 4477 behind it; task started 2026-12-17 15:08:01)
  Branch: work/fix-rescue-codegen-bytes-split-no-sep-crashes-after-first-pi
