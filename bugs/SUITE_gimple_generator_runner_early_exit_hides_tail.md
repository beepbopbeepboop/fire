# SUITE: test_gimple_generator_runner.py stops at its mid-run `if _FAIL` checkpoint and hides the last 8 cases

**Status:** open. Found 2026-12-09 while verifying a codegen fix in this file.
This is the file's OWN runner (`run_tests()`), not `tools/suite.py`.

## What I ran

    python3 test_gimple_generator_runner.py     # on the tree that still had
                                               # the fsutil case red

It ran to the end and printed:

    524 passed, 1 failed

but the file holds 535 cases at that commit (525 before the two cases the
codegen fix added), and the FAILED one was
`cpp_fsutil_iter_files_walk_tree_glob_tree`. The last eight cases never ran:

    generator_nested_def_and_class_are_their_own_scope
    generator_nested_reads_enclosing_param
    generator_nested_reads_enclosing_local
    generator_nested_handle_bound_then_next
    generator_nested_rebound_after_def_sees_new_value
    generator_nested_nonlocal_write_reaches_enclosing
    flag_instance_iter_via_iter_member_alias
    method_returns_generator_via_subclass_inchain

With that one case fixed the same command runs all 535 and reports
`535 passed, 0 failed`, so the eight are not broken; they are skipped.

## Cause

`run_tests()` carries a mid-run checkpoint just after
`generator_variadic_lambda_five_leading_params_refused` (search for the first
`if _FAIL:` in the function):

    if _FAIL:
        print(f"\n{_PASS} passed, {_FAIL} failed")
        raise SystemExit(1)

It predates the tail cases (2026-07-26, commit 350bf97db) and exits the whole
run on any earlier failure. The end-of-function summary already does the same
print + exit, so the checkpoint only shortens the run.

## Why it matters

The tally from a red run reads like a complete one: `524 passed, 1 failed`
looks like "525 cases, one broken", not "the last 8 were never executed".
That is exactly the failure a red tally must not hide, and it is how a real
regression in the tail block can go unreported for as long as anything earlier
is red. (It also cost a verification cycle here: the before/after case counts
looked inconsistent until this checkpoint was found.)

## Next step

Drop the mid-run checkpoint; keep the end-of-function summary. Then a red run
still exits 1, but only after every case has reported, and the tally's
counters add up to the file's case count.
