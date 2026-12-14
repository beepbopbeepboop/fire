#!/usr/bin/env python3
"""Regression pin for the DROP decision on the finished branch
`work/fix-rescue-gate-check-silentnoop-lean-timeout` (its LAND doc was
deleted).

The doc asked whether the finished branch (tip e60dc2bae, also saved as
refs/archive/work/fix-rescue-gate-check-silentnoop-lean-timeout; 3 commits
ahead of merge-base 05bf9b8c0, ~7290 commits behind master at the
assessment) should land. Assessed on current master: all three commits
are already there, patch-equivalent or superseded, so the decision was
DROP: land nothing, delete the LAND doc.

   * add99e5a9, "Fix silentnoop Lean timeout bounds docstring" (align the
     formal/lean.py docstring's LIBRARY bounds with the code, and delete
     the original GATE doc for the silentnoop job). `git cherry master
     <branch>` marks it `+` only because the dangling-refs baseline hunks
     diverged; its substance landed on master as 973865e8c (same
     docstring change, same GATE doc deletion). Master then moved past
     it: 6c85c23b7 raised the library bounds to the measured ~85 min
     ProofLib build (10800 s wall / 30000 s CPU) and rewrote the
     docstring and the constants' comment to say so. Landing add99e5a9
     now would regress the docstring to bounds the code no longer has.
   * 1fde801d0, "parser: terminate a bracket-default sub-stream with
     EOF" (a bracket-parameter default ending in a STRING left the
     implicit-concatenation loop in `_parse_primary` spinning forever:
     35 GB of footprint at ~1-2 GB RSS) — marked `-` by `git cherry`,
     patch-equivalent on master (landed as 53284f080 / eb4bffb82, with
     the additional 5 s-alarm regression test
     test_string_default_ends_its_sub_stream in
     test_new_syntax_parsing.py that the branch lacked). Present at HEAD
     in `_parse_bracket_param_default` (the EOF append).
   * e60dc2bae, "memcap/memslot: measure phys_footprint, not RSS"
     (macOS compresses and swaps cold dirty pages out of RSS, so no RSS
     ceiling ever fired) — also marked `-` by `git cherry`; identical to
     342c6c93c on master (same tools/memcap.py, tools/procrun.py and
     test_procrun.py footprint tests). Master has since extended
     procrun/memcap further (261b6690a adds memcap's wall-clock limit),
     so landing the branch tip would regress them.

This pin holds the decision's end-state facts, so a red means the DROP
was wrong in a way worth re-deciding:

1. the LAND doc stays deleted — its existence means "the decision is
   pending"; this test FAILED while the doc was in the tree and passes
   from the drop commit (its own commit);
2. the original GATE doc for the silentnoop lean timeout is not
   resurrected (973865e8c deleted it when its fix landed);
3. formal/lean.py's docstring still states the bounds the code carries
   (10800 / 30000, from 6c85c23b7) — not the branch's stale 3600 pair;
4. the parser's bracket-default sub-stream still terminates with an EOF
   token inside `_parse_bracket_param_default` (1fde801d0's fix, on
   master as 53284f080), and the string-default regression test that
   landed with it is still in test_new_syntax_parsing.py;
5. procrun still measures phys_footprint via proc_pid_rusage
   (e60dc2bae's fix, on master as 342c6c93c), its footprint tests are
   still in test_procrun.py, and memcap still carries the wall-clock
   limit master added after the branch (261b6690a).

Named for the per-bug pin family (test_regress_land_*), so it runs by
`python3 test_regress_land_fix_rescue_gate_check_silentnoop_lean_timeout.py`
without a suite registration.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# The sentence the fix added inside _parse_bracket_param_default
# (53284f080 on master).
PARSER_EOF_MARKER = "The span is a sub-stream: terminate it with an EOF token"


def _read(relpath):
    with open(os.path.join(HERE, relpath), encoding='utf-8') as f:
        return f.read()


def test_land_doc_is_deleted():
    doc = os.path.join(HERE, 'bugs', 'LAND-fix-rescue-gate-check-'
                       'silentnoop-lean-timeout' + '.md')  # deliberate: pins that this doc stays deleted
    assert not os.path.exists(doc), (
        'the LAND doc exists — the DROP decision for '
        'work/fix-rescue-gate-check-silentnoop-lean-timeout is undone. '
        'All three branch commits are on master, patch-equivalent or '
        'superseded (see the docstring), and belong to the drop commit, '
        'not the tree')


def test_original_gate_doc_is_not_resurrected():
    doc = os.path.join(HERE, 'bugs', 'mid',
                       'GATE_check_silentnoop_lean_timeout' + '.md')  # deliberate: pins that the fixed bug's doc stays deleted
    assert not os.path.exists(doc), (
        'the original GATE doc for the silentnoop lean timeout exists '
        'again — 973865e8c deleted it when the docstring fix landed, and '
        '6c85c23b7 then raised the bounds to the measured ProofLib build')


def test_lean_library_bounds_docstring_matches_code():
    src = _read(os.path.join('formal', 'lean.py'))
    assert 'LIBRARY_WALL_S = 10800.0' in src, (
        'formal/lean.py no longer carries the 10800 s library wall bound '
        '6c85c23b7 set from the measured ~85 min ProofLib build')
    assert 'LIBRARY_CPU_S = 30000.0' in src, (
        'formal/lean.py no longer carries the 30000 s library CPU bound')
    assert 'LIBRARY_WALL_S = 10800' in src and 'LIBRARY_CPU_S = 30000' in src, (
        'the lean.py docstring no longer states the 10800 / 30000 bounds '
        'the code carries — the alignment add99e5a9 (landed as 973865e8c, '
        'superseded by 6c85c23b7) existed to keep true')
    assert 'LIBRARY_WALL_S = 3600' not in src, (
        'the docstring regressed to the branch-era 3600 pair, which the '
        '10800 s code no longer matches')


def test_parser_bracket_default_sub_stream_terminates_with_eof():
    src = _read('fire_compiler.py')
    m = re.search(r"def _parse_bracket_param_default\(self\):.*?(?=\n    def )",
                  src, re.S)
    assert m is not None, (
        '_parse_bracket_param_default is gone from fire_compiler.py')
    assert PARSER_EOF_MARKER in m.group(0), (
        'the bracket-default sub-stream no longer ends in an EOF token — '
        'the pre-fix `_parse_primary` loop spins forever on a STRING-ending '
        'default (35 GB of footprint; 1fde801d0, landed as 53284f080)')


def test_string_default_regression_test_is_on_master():
    src = _read('test_new_syntax_parsing.py')
    assert 'def test_string_default_ends_its_sub_stream(' in src, (
        'the string-default regression test (5 s alarm) is gone from '
        'test_new_syntax_parsing.py — that test is part of 53284f080 '
        'that the dropped branch never carried')


def test_procrun_measures_phys_footprint():
    src = _read(os.path.join('tools', 'procrun.py'))
    assert 'def footprint_kb(' in src, (
        'tools/procrun.py no longer carries footprint_kb — memcap/memslot '
        'would read RSS again, which macOS compresses and swaps out of '
        'sight (e60dc2bae, landed as 342c6c93c)')
    assert 'proc_pid_rusage' in src, (
        'footprint without proc_pid_rusage: the libproc read and its '
        'None-never-0 fallback discipline are documented in procrun.py')


def test_procrun_footprint_tests_are_on_master():
    src = _read('test_procrun.py')
    assert 'def test_footprint_kb_sees_a_live_allocation(' in src, (
        'the footprint regression tests are gone from test_procrun.py — '
        'they are the coverage that landed with 342c6c93c')


def test_memcap_wall_clock_limit_is_on_master():
    src = _read(os.path.join('tools', 'memcap.py'))
    assert 'DEFAULT_TIME_LIMIT_MIN' in src, (
        'memcap lost the wall-clock limit 261b6690a added after the '
        'branch — that later commit is precisely why landing e60dc2bae '
        'wholesale would regress master')


if __name__ == '__main__':
    tests = (test_land_doc_is_deleted,
             test_original_gate_doc_is_not_resurrected,
             test_lean_library_bounds_docstring_matches_code,
             test_parser_bracket_default_sub_stream_terminates_with_eof,
             test_string_default_regression_test_is_on_master,
             test_procrun_measures_phys_footprint,
             test_procrun_footprint_tests_are_on_master,
             test_memcap_wall_clock_limit_is_on_master)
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
