#!/usr/bin/env python3
"""Regression pin for the DROP decision on the finished branch
`work/fix-rescue-diagnostics-mlir-annotations-part1` (its LAND doc was
deleted).

The doc asked whether the finished branch (tip 5907b57a0, also saved as
refs/archive/work/fix-rescue-diagnostics-mlir-annotations-part1; the same
branch is work/bug-diagnostics-mlir-annotations-part1, whose task the
controller retired as `abandoned`) should land. Assessed on current master:
it carries no unique content, so the decision was DROP — land nothing,
delete the LAND doc.

The assessment, re-measured on master at this commit:

   * the branch's only non-merge commit a1ddad4a3, "parser: terminate a
     bracket-default sub-stream with EOF (unbounded memory growth)", is
     patch-equivalent to eb4bffb82 on master — `git cherry master <branch>`
     marks it `-`, and the marker it adds to
     `_parse_bracket_param_default` is present at HEAD verbatim;
   * eb4bffb82 additionally landed the regression test the branch's own
     commit message promises but does not carry:
     test_new_syntax_parsing.py::test_string_default_ends_its_sub_stream
     (a 5 s alarm, so a recurrence fails fast instead of consuming 35 GB
     of footprint);
   * the merge at the branch tip (5907b57a0, parents a1ddad4a3 and the
     then-current master edcdda146) has a tree identical to edcdda146:
     `git diff 5907b57a0^2 5907b57a0` is empty, so the branch has nothing
     beyond that one already-landed patch;
   * the original claim, bug:DIAGNOSTICS_mlir_annotations-part1, is closed
     on master: its doc and the parent hard doc were deleted with the fixes
     (17956b8a6 / e9d416068), and test_mlir_annotation_diagnostic.py pins
     the refusals the work was about. The branch's rescued commit is an
     unrelated parser hang found along the way, not MLIR diagnostics.

This pin holds the decision's end-state facts, so a red means the DROP was
wrong in a way worth re-deciding. It FAILED while the LAND doc was in the
tree (its existence means "the decision is pending") and passes from the
drop commit, its own commit.

This is the same end state the earlier DROP commits for this doc recorded
(37b7b2a40, 50d8cf388); the controller re-filed the question and the doc
came back, and this pin is what makes a third resurrection fail loudly
instead of dispatching another worker at the same dead branch.

Named for the per-bug pin family (test_suite.py's _DECLARED_BY_RULE), so
it runs by `python3 test_regress_land_fix_rescue_diagnostics_mlir_annotations_part1.py`
without a suite registration.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Built from its components rather than written as a `bugs/...` literal: the
# doc is deliberately gone, and a spelled-out path is a dangling citation to
# tools/dangling_doc_refs.py's walk (the same reason the other
# test_regress_land_* pins build their doc paths).
LAND_DOC = os.path.join(HERE, 'bugs',
                        'LAND-fix-rescue-diagnostics-mlir-annotations-part1.md')


def _read(relpath):
    with open(os.path.join(HERE, relpath), encoding='utf-8') as f:
        return f.read()


def test_land_doc_is_deleted():
    assert not os.path.exists(LAND_DOC), (
        'the LAND doc exists — the DROP decision for '
        'work/fix-rescue-diagnostics-mlir-annotations-part1 is undone. Its '
        'only commit (a1ddad4a3) is patch-equivalent to eb4bffb82 on master '
        'and its merge tree is identical to its master parent '
        '(git diff 5907b57a0^2 5907b57a0 is empty); the original MLIR '
        'diagnostics claim is closed. There is nothing to land.')


def test_parser_bracket_default_fix_is_on_master():
    src = _read('fire_compiler.py')
    assert 'The span is a sub-stream: terminate it with an EOF token' in src, (
        'the bracket-default sub-stream no longer ends in an EOF token — the '
        'pre-fix `_parse_primary` loop spins forever on a STRING-ending '
        'default (35 GB of footprint; a1ddad4a3, landed as eb4bffb82)')


def test_the_regression_test_the_branch_claimed_is_on_master():
    src = _read('test_new_syntax_parsing.py')
    assert 'def test_string_default_ends_its_sub_stream(' in src, (
        'the string-default regression test (5 s alarm) is gone from '
        'test_new_syntax_parsing.py — it is the part of eb4bffb82 '
        'a1ddad4a3 claimed but never carried')


def test_original_mlir_diagnostics_coverage_is_on_master():
    src = _read('test_mlir_annotation_diagnostic.py')
    for name in ('test_int_literal_to_mlir_type_is_refused',
                 'test_variable_argument_is_refused_at_argument',
                 'test_mlir_attr_of_another_type_is_refused_at_argument'):
        assert 'def %s(' % name in src, (
            '%s is gone from test_mlir_annotation_diagnostic.py — the '
            'coverage that closed bug:DIAGNOSTICS_mlir_annotations-part1 '
            'has been deleted' % name)


if __name__ == '__main__':
    tests = (test_land_doc_is_deleted,
             test_parser_bracket_default_fix_is_on_master,
             test_the_regression_test_the_branch_claimed_is_on_master,
             test_original_mlir_diagnostics_coverage_is_on_master)
    failures = 0
    for fn in tests:
        try:
            fn()
            print('PASS  %s' % fn.__name__)
        except AssertionError as e:
            failures += 1
            print('FAIL  %s: %s' % (fn.__name__, e))
    print('\n%d passed, %d failed, %d checks'
          % (len(tests) - failures, failures, len(tests)))
    sys.exit(1 if failures else 0)
