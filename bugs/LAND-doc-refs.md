# Land: should finished branch fix-gate-doc-refs land?

**Branch:** `work/fix-gate-doc-refs` (task `fix-gate-doc-refs`; its tip is also saved as `refs/archive/work/fix-gate-doc-refs`, so dropping it loses nothing).
**Age:** last commit 2026-12-14, first unlanded commit 2026-12-14; 1 commit(s) ahead of master, 3 behind it; task started 2026-12-14 00:46:19
**Original work:** The full gate (b11f1eed) is red on master in job `doc-refs`. Last working commit: 52c275088e. First not working: c7fd5a36ac. Read the failing output in /Users/mrs/net/chatgpt/claude/work-verify/verify
**Original claims:** gate:doc-refs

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
- 2026-12-14 00:59:20: conflicts with master (last commit 2026-12-14, first unlanded commit 2026-12-14; 1 commit(s) ahead of master, 3 behind it; task started 2026-12-14 00:46:19)
  Branch: work/fix-gate-doc-refs
  Conflicting files: bugs/GIR_selfhost_worklist-part2-part2-part2.md, the QA formal postcheckin part-1 doc (since deleted with its peak-row refresh), bugs/hard/COMPILE_FAIL_Lib_contextlib_request_for_member_module_in_something_not_a_structure_or_union.md, bugs/hard/GATE_red_recover-land_2026-11-02-part5-part2.md, test_instance_module_object_links_sidecar.py, tools/suite.py
