# Land: should finished branch bug-gate-pydiff-ratchet land?

**Branch:** `work/bug-gate-pydiff-ratchet` (task `bug-gate-pydiff-ratchet`; its tip is also saved as `refs/archive/work/bug-gate-pydiff-ratchet`, so dropping it loses nothing).
**Age:** last commit 2026-12-15, first unlanded commit 2026-12-15; 1 commit(s) ahead of master, 118 behind it; task started 2026-12-15 08:38:37
**Original work:** Fix the gate pydiff-ratchet red (classes/12_linked_list_nodes and params/39_sorted_copy_vs_inplace answered wrong vs CPython) at its ROOT CAUSE; its doc was deleted by the landing that re-enabled the job. Read the doc's Status/next step first; it may already be fixed on master (then delete the doc with a pinning test, or report). QUICK tests
**Original claims:** bug:gate-pydiff-ratchet, gate:pydiff-ratchet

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
- 2026-12-15 12:36:16: conflicts with master (last commit 2026-12-15, first unlanded commit 2026-12-15; 1 commit(s) ahead of master, 118 behind it; task started 2026-12-15 08:38:37)
  Branch: work/bug-gate-pydiff-ratchet
  Conflicting files: mojo/backend_gimple/emit_exprs.py
- 2026-12-15 14:50:33: conflicts with master (last commit 2026-12-15, first unlanded commit 2026-12-15; 2 commit(s) ahead of master, 85 behind it; task started 2026-12-15 13:00:26)
  Branch: work/bug-land-gate-pydiff-ratchet
  Conflicting files: bugs/LAND-globcompiled-2.md, mojo/backend_gimple/emit_exprs.py, test_gimple.py
