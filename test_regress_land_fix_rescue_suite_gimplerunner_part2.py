#!/usr/bin/env python3
"""Regression pin for the DROP decision on the landed branch
`work/fix-rescue-suite-gimplerunner-part2` (its LAND doc was deleted).

The doc asked whether the finished branch (tip 0d0a98f07, also saved as
refs/archive/work/fix-rescue-suite-gimplerunner-part2; 5 commits ahead of
its merge-base ed61a7a83, measured 4807 commits behind master at the
assessment) should land. Assessed on current master: every code commit is
already there, patch-equivalent, and master has since moved past both —
so the decision was DROP: land nothing, delete the LAND doc.

   * 47938454a, "parser: terminate a bracket-default sub-stream with EOF"
     (a bracket-parameter default ending in a STRING left the implicit-
     concatenation loop in `_parse_primary` spinning forever: 35 GB of
     footprint, 90 GB of swap) — `git cherry master <branch>` marks it
     `-`, patch-equivalent already in master. It landed as d7067e347 with
     the identical fire_compiler.py hunk PLUS the regression test the
     branch lacked (test_new_syntax_parsing.py::
     test_string_default_ends_its_sub_stream, a 5 s alarm so a recurrence
     fails fast instead of consuming memory). Present at HEAD in
     `_parse_bracket_param_default` (the EOF append).
   * 0d0a98f07, "memcap/memslot: measure phys_footprint, not RSS"
     (macOS compresses and swaps cold dirty pages out of RSS, so no RSS
     ceiling ever fired) — also marked `-` by `git cherry`; its patch,
     normalised for commit header and index lines, is identical to
     342c6c93c on master, which carries the same test_procrun.py footprint
     tests. Master has since extended both files (261b6690a adds memcap's
     wall-clock limit and procrun's TIMEOUT outcome), so landing the
     branch tip would regress them.
   * 49db0c726 / 42f60b432 / afab99f1b, the three SUITE_gimplerunner-part2
     split docs (part1 identify, part2 analyse, part3 root-cause) — empty
     goal/acceptance templates with no findings, written for a plan
     master already superseded: on 2026-11-12 b77b03b14 deleted the 13
     superseded SUITE_gimplerunner docs, including the hard/ part2 doc
     these split from. The still-open gimplerunner red is tracked on
     master by its own gate doc, which this decision leaves alone.
     Resurrecting the scaffolds would re-add docs master deliberately
     deleted, with none of the analysis they promised.

This pin holds the decision's end-state facts, so a red means the DROP
was wrong in a way worth re-deciding:

1. the LAND doc stays deleted — its existence means "the decision is
   pending"; this test FAILED while the doc was in the tree and passes
   from the drop commit (its own commit);
2. the three split-doc scaffolds are not resurrected;
3. the parser's bracket-default sub-stream still terminates with an EOF
   token inside `_parse_bracket_param_default` (47938454a's fix, on
   master as d7067e347), and the string-default regression test that
   landed with it is still in test_new_syntax_parsing.py;
4. procrun still measures phys_footprint via proc_pid_rusage
   (0d0a98f07's fix, on master as 342c6c93c), and its footprint tests are
   still in test_procrun.py.

Named for the per-bug pin family (test_suite.py's _DECLARED_BY_RULE), so
it runs by `python3 test_regress_land_fix_rescue_suite_gimplerunner_part2.py`
without a suite registration.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# The sentence the fix added inside _parse_bracket_param_default
# (d7067e347 on master).
PARSER_EOF_MARKER = "The span is a sub-stream: terminate it with an EOF token"


def _read(relpath):
    with open(os.path.join(HERE, relpath), encoding='utf-8') as f:
        return f.read()


def test_land_doc_is_deleted():
    doc = os.path.join(HERE, 'bugs', 'LAND-fix-rescue-suite-gimplerunner-part2.md')  # deliberate: pins that this doc stays deleted
    assert not os.path.exists(doc), (
        'the LAND doc exists — the DROP decision for '
        'work/fix-rescue-suite-gimplerunner-part2 is undone. Both code '
        'commits are patch-equivalent on master (see the docstring) and '
        'belong to the drop commit, not the tree')


def test_split_doc_scaffolds_are_not_resurrected():
    for part in ('part1', 'part2', 'part3'):
        doc = os.path.join(HERE, 'bugs',
                           'SUITE_gimplerunner-part2-%s.md' % part)  # deliberate: pins that these scaffolds stay deleted
        assert not os.path.exists(doc), (
            'the %s split scaffold exists again — master deleted the '
            'superseded SUITE_gimplerunner family on 2026-11-12 '
            '(b77b03b14); the branch\'s empty templates belong to the '
            'drop commit, not the tree' % part)


def test_parser_bracket_default_sub_stream_terminates_with_eof():
    src = _read('fire_compiler.py')
    m = re.search(r"def _parse_bracket_param_default\(self\):.*?(?=\n    def )",
                  src, re.S)
    assert m is not None, (
        '_parse_bracket_param_default is gone from fire_compiler.py')
    assert PARSER_EOF_MARKER in m.group(0), (
        'the bracket-default sub-stream no longer ends in an EOF token — '
        'the pre-fix `_parse_primary` loop spins forever on a STRING-ending '
        'default (35 GB of footprint; 47938454a, landed as d7067e347)')


def test_string_default_regression_test_is_on_master():
    src = _read('test_new_syntax_parsing.py')
    assert 'def test_string_default_ends_its_sub_stream(' in src, (
        'the string-default regression test (5 s alarm) is gone from '
        'test_new_syntax_parsing.py — that test is the part of d7067e347 '
        'the dropped branch never carried')


def test_procrun_measures_phys_footprint():
    src = _read('tools/procrun.py')
    assert 'def footprint_kb(' in src, (
        'tools/procrun.py no longer carries footprint_kb — memcap/memslot '
        'would read RSS again, which macOS compresses and swaps out of '
        'sight (0d0a98f07, landed as 342c6c93c)')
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
             test_split_doc_scaffolds_are_not_resurrected,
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
