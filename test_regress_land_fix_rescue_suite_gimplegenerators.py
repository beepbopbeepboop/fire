#!/usr/bin/env python3
"""Regression pin for the DROP decision on the finished branch
`work/fix-rescue-suite-gimplegenerators` (its LAND doc was deleted).

The doc asked whether the finished branch (tip adc75e498, also saved as
refs/archive/work/fix-rescue-suite-gimplegenerators; 3 commits ahead of its
merge-base 871b05790, 5620 commits behind master at the assessment) should
land. Assessed on current master: both code commits are already there,
patch-equivalent, and master has since moved past both — so the decision
was DROP: land nothing, delete the LAND doc.

The integrator re-filed the same doc on 2026-12-11 (f95bc0ff4, now naming the
branch tip 933376e27 with 2 commits and 7574 behind). The assessment was
re-run against that tree and is unchanged: `git cherry master 933376e27`
still marks both commits `-`, so it was dropped again, and the second
deletion is commit 2 of this pin's own history.

   * aeecf331a, "parser: terminate a bracket-default sub-stream with EOF"
     (a bracket-parameter default ending in a STRING left the implicit-
     concatenation loop in `_parse_primary` spinning forever: 35 GB of
     footprint, 90 GB of swap) — `git cherry master <branch>` marks it
     `-`, patch-equivalent already in master. It landed as eb4bffb82 with
     the identical 8 fire_compiler.py lines PLUS the regression test the
     branch lacked (test_new_syntax_parsing.py::
     test_string_default_ends_its_sub_stream, a 5 s alarm so a recurrence
     fails fast instead of consuming memory). Present at HEAD in
     `_parse_bracket_param_default` (the EOF append).
   * 933376e27, "memcap/memslot: measure phys_footprint, not RSS"
     (macOS compresses and swaps cold dirty pages out of RSS, so no RSS
     ceiling ever fired) — also marked `-` by `git cherry`; it is
     identical to 342c6c93c on master (same tools/memcap.py,
     tools/procrun.py and test_procrun.py footprint tests). Master has
     since extended procrun/memcap further (261b6690a adds memcap's
     wall-clock limit), so landing the branch tip would regress them.
   * adc75e498, the restored SUITE_gimplegenerators planning doc
     (SUITE_gimplegenerators.md, deleted; 10 failing cases measured on the
     branch, whose base 871b05790 predates master's fixes) — superseded
     twice over. Master deleted that doc in 2d412d0ca (2026-11-12), when
     its fix (with e6c5b89d3, tagged dir-iterator yields as str, not raw
     pointers, and 94635584f, received_or_str_operand_cpp) made the suite
     pass; the branch's 440/10 measurement was taken on a base missing
     those fixes, so its inventory describes a tree master no longer has.
     The still-open gimplegenerators red on today's master (a later,
     different regression, first bad eb2c09f1d5) is tracked by
     bugs/gate-gimplegenerators.md, which this decision leaves alone.
     Resurrecting the mid/ doc would re-add a second, stale doc for
     the same job beside the gate doc that now owns it.

This pin holds the decision's end-state facts, so a red means the DROP
was wrong in a way worth re-deciding:

1. the LAND doc stays deleted — its existence means "the decision is
   pending"; this test FAILED while the doc was in the tree and passes
   from the drop commit (its own commit);
2. the restored mid/ planning doc is not resurrected;
3. the parser's bracket-default sub-stream still terminates with an EOF
   token inside `_parse_bracket_param_default` (aeecf331a's fix, on
   master as eb4bffb82), and the string-default regression test that
   landed with it is still in test_new_syntax_parsing.py;
4. procrun still measures phys_footprint via proc_pid_rusage
   (933376e27's fix, on master as 342c6c93c), and its footprint tests are
   still in test_procrun.py.

Named for the per-bug pin family (test_suite.py's _DECLARED_BY_RULE), so
it runs by `python3 test_regress_land_fix_rescue_suite_gimplegenerators.py`
without a suite registration.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# The sentence the fix added inside _parse_bracket_param_default
# (eb4bffb82 on master).
PARSER_EOF_MARKER = "The span is a sub-stream: terminate it with an EOF token"


def _read(relpath):
    with open(os.path.join(HERE, relpath), encoding='utf-8') as f:
        return f.read()


def test_land_doc_is_deleted():
    doc = os.path.join(HERE, 'bugs', 'LAND-fix-rescue-suite-gimplegenerators.md')  # deliberate: pins that this doc stays deleted
    assert not os.path.exists(doc), (
        'the LAND doc exists — the DROP decision for '
        'work/fix-rescue-suite-gimplegenerators is undone. Both code '
        'commits are patch-equivalent on master (see the docstring) and '
        'belong to the drop commit, not the tree')


def test_mid_planning_doc_is_not_resurrected():
    doc = os.path.join(HERE, 'bugs', 'mid', 'SUITE_gimplegenerators.md')  # deliberate: pins that the deleted planning doc stays dropped
    assert not os.path.exists(doc), (
        'the mid/ SUITE_gimplegenerators planning doc exists again — '
        'master deleted it in 2d412d0ca when '
        'e6c5b89d3/94635584f/2d412d0ca made the suite '
        'pass, and the branch\'s 10-case inventory was measured on base '
        '871b05790, before those fixes. The still-open red is tracked by '
        'bugs/gate-gimplegenerators.md')


def test_parser_bracket_default_sub_stream_terminates_with_eof():
    src = _read('fire_compiler.py')
    m = re.search(r"def _parse_bracket_param_default\(self\):.*?(?=\n    def )",
                  src, re.S)
    assert m is not None, (
        '_parse_bracket_param_default is gone from fire_compiler.py')
    assert PARSER_EOF_MARKER in m.group(0), (
        'the bracket-default sub-stream no longer ends in an EOF token — '
        'the pre-fix `_parse_primary` loop spins forever on a STRING-ending '
        'default (35 GB of footprint; aeecf331a, landed as eb4bffb82)')


def test_string_default_regression_test_is_on_master():
    src = _read('test_new_syntax_parsing.py')
    assert 'def test_string_default_ends_its_sub_stream(' in src, (
        'the string-default regression test (5 s alarm) is gone from '
        'test_new_syntax_parsing.py — that test is the part of eb4bffb82 '
        'the dropped branch never carried')


def test_procrun_measures_phys_footprint():
    src = _read('tools/procrun.py')
    assert 'def footprint_kb(' in src, (
        'tools/procrun.py no longer carries footprint_kb — memcap/memslot '
        'would read RSS again, which macOS compresses and swaps out of '
        'sight (933376e27, landed as 342c6c93c)')
    assert 'proc_pid_rusage' in src, (
        'footprint without proc_pid_rusage: the libproc read and its '
        'None-never-0 fallback discipline are documented in procrun.py')


def test_procrun_footprint_tests_are_on_master():
    src = _read('test_procrun.py')
    assert 'def test_footprint_kb_sees_a_live_allocation(' in src, (
        'the footprint regression tests are gone from test_procrun.py — '
        'they are the coverage that landed with 342c6c93c')


if __name__ == '__main__':
    tests = (test_land_doc_is_deleted,
             test_mid_planning_doc_is_not_resurrected,
             test_parser_bracket_default_sub_stream_terminates_with_eof,
             test_string_default_regression_test_is_on_master,
             test_procrun_measures_phys_footprint,
             test_procrun_footprint_tests_are_on_master)
    failures = 0
    for fn in tests:
        try:
            fn()
            print(f'PASS  {fn.__name__}')
        except AssertionError as e:
            failures += 1
            print(f'FAIL  {fn.__name__}: {e}')
    print(f'\n{len(tests) - failures} passed, {failures} failed, {len(tests)} checks')
    sys.exit(1 if failures else 0)
