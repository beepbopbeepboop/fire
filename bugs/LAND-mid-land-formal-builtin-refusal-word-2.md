# Land: should finished branch bug-mid-land-formal-builtin-refusal-word-2 land?

**Branch:** `work/bug-mid-land-formal-builtin-refusal-word-2` (task `bug-mid-land-formal-builtin-refusal-word-2`; its tip is also saved as `refs/archive/work/bug-mid-land-formal-builtin-refusal-word-2`, so dropping it loses nothing).
**Age:** last commit 2026-12-11, first unlanded commit 2026-12-10; 4 commit(s) ahead of master, 595 behind it; task started 2026-12-11 11:57:27
**Original work:** An earlier attempt left 3 commit(s) on branch work/bug-mid-land-formal-builtin-refusal-word, which you start from. Read `git log master..HEAD` and `git diff master...HEAD` first. That branch deleted t
**Original claims:** bug:LAND-formal-builtin-refusal-wording-5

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
- 2026-12-11 12:10:50: conflicts with master (last commit 2026-12-11, first unlanded commit 2026-12-10; 4 commit(s) ahead of master, 595 behind it; task started 2026-12-11 11:57:27)
  Branch: work/bug-mid-land-formal-builtin-refusal-word-2
  Conflicting files: bugs/LAND-gir-selfhost-worklist-part3-par-2.md, bugs/LAND-suite-test-regression-param-callee-u.md, bugs/OPEN_WORK.md, bugs/hard/GIR_selfhost_worklist-part10.md, bugs/hard/README.md, bugs/hard/gate-native-dumpfull.md, bugs/hard/GIR_selfhost_worklist-part4-part1.md, formal/hostmods/operator.mojo, mojo/backend_gimple/device_glue.py, mojo/backend_gimple/emit_calls.py, mojo/backend_gimple/emit_methods.py, mojo/backend_gimple/module_gen.py, runtime/fire_runtime.c, test_doc_refs_ratchet_regress.py, test_formal_lean_proof_memory_ceiling.py, test_gimple_list_repr_precedence.py, test_gimple_module_passes.py, test_gimple_runner.py, test_gimple_string_nul_literal.py, test_gir_selfhost_worklist_part4_part1.py, test_gir_selfhost_worklist_part4_part2.py, test_gir_selfhost_worklist_part9.py, test_minmax_frees_fresh_operand.py, test_sorted_frees_fresh_operand.py, test_suite.py, tools/suite.py
