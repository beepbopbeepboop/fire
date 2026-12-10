SPLIT: LAND-codegen-bignum-coercion-site-gaps-part1, LAND-codegen-bignum-coercion-site-gaps-part2, LAND-codegen-bignum-coercion-site-gaps-part3 (fixed upstream on master, commit c4e54abe5: the materialization-site refusal in `_range_bound_word`, pinned by test_gimple_range_bignum_bound_refuses_instead_of_materializing; doc deleted), LAND-codegen-bignum-coercion-site-gaps-part4 (pinned lenient on master, commit c4e54abe5: the struct-field bignum store keeps the exact box, pinned by test_gimple_struct_int64_field_bignum_store_is_lenient_matches_cpython; doc deleted)
# Land: should finished branch bug-codegen-bignum-coercion-site-gaps land?

**Branch:** `work/bug-codegen-bignum-coercion-site-gaps` (task `bug-codegen-bignum-coercion-site-gaps`; its tip is also saved as `refs/archive/work/bug-codegen-bignum-coercion-site-gaps`, so dropping it loses nothing).
**Age:** last commit 2026-12-08, first unlanded commit 2026-12-08; 2 commit(s) ahead of master, 36 behind it; task started 2026-12-08 13:13:50
**Original work:** Fix the bignum coercion-site gaps at their ROOT CAUSE (the `chr` bound check, exact `int(float)` past int64, and `range(2**100)`), now FIXED: `chr` raises CPython's ValueError, `int(float)` boxes the exact integer, and a bignum range is lazy while `list(range(2**100))` refuses with CPython's OverflowError. Read the task's Status/next step first; it may already be fixed on master (then delete the doc with a pinning test, or report
**Original claims:** bug:CODEGEN_bignum_coercion_site_gaps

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
- 2026-12-08 14:07:26: conflicts with master (last commit 2026-12-08, first unlanded commit 2026-12-08; 2 commit(s) ahead of master, 36 behind it; task started 2026-12-08 13:13:50)
  Branch: work/bug-codegen-bignum-coercion-site-gaps
  Conflicting files: README.md
