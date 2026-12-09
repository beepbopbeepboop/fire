# Land: should finished branch fix-rescue-land-compile-fail-tools-cases-generator-a-3 land?

**Branch:** `work/fix-rescue-land-compile-fail-tools-cases-generator-a-3` (task `fix-rescue-land-compile-fail-tools-cases-generator-a-3`; its tip is also saved as `refs/archive/work/fix-rescue-land-compile-fail-tools-cases-generator-a-3`, so dropping it loses nothing).
**Age:** last commit 2026-12-09, first unlanded commit 2026-12-09; 1 commit(s) ahead of master, 5 behind it; task started 2026-12-09 12:33:34
**Original work:** You are RESCUING work a dead attempt left behind: branch work/fix-rescue-land-compile-fail-tools-cases-generator-a-2 carries 2 commit(s) master does not (its worktree was /Users/mrs/net/chatgpt/claude
**Original claims:** bug:LAND-compile-fail-tools-cases-generator-a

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
- 2026-12-09 12:43:14: worker says PARTIAL, not DONE, and no bug doc is left to continue it on (last commit 2026-12-09, first unlanded commit 2026-12-09; 1 commit(s) ahead of master, 5 behind it; task started 2026-12-09 12:33:34)
  Branch: work/fix-rescue-land-compile-fail-tools-cases-generator-a-3
- 2026-12-09 (rescue worker, a-3 round): assessed, NOT landed; the doc stays open.
  - Branch content: one commit `2ec19a73e` ("synthesize @dataclass __eq__ in the compiled path, gap 3 step 1"),
    based on `6343b8d88`, 6 commits behind master. It touches `ast_rewriter.py` (+ `desugar_dataclass_eq`,
    `_dataclass_options`), `test_dataclass_eq_compiled.py` (new), and `bugs/CODEGEN_dataclass_eq_and_struct_set_membership.md`.
  - Master does not have it: `grep desugar_dataclass_eq ast_rewriter.py` on master is empty. Master's
    `ast_rewriter.py` is the same file the branch rewrites; the branch's change is additive, so a merge
    is not obviously conflicting, but it was NOT merged or tested in this round.
  - Test: `test_dataclass_eq_compiled.py` is a `fire.py build` of a probe (~3 min cold), so it was not run
    here; its expected result (fails on master, passes on the branch) is unverified.
  - Blocker: the change lives in `bug:CODEGEN_dataclass_eq_and_struct_set_membership`, which
    `tools/control.py claims` shows held by `bug-codegen-dataclass-eq-and-struct-set`. Landing would edit that
    worker's area. Decision left to the controller: (a) wait for that worker to land its own version and
    DROP this branch, or (b) hand the branch to that worker to rebase and land under their claim.
  - Archive ref `refs/archive/work/fix-rescue-land-compile-fail-tools-cases-generator-a-3` is the safety copy.
