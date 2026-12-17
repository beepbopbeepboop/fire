#!/usr/bin/env python3
"""Regression pin for the DROP decision on the finished branch
`work/fix-rescue-gate-check-silentnoop-lean-timeout` (its LAND doc was
deleted).

The doc asked whether the finished branch (tip e60dc2bae at the first
assessment, also saved as
refs/archive/work/fix-rescue-gate-check-silentnoop-lean-timeout; 3 commits
ahead of merge-base 05bf9b8c0, ~7290 commits behind master at that
assessment) should land. Assessed on current master: all three commits
are already there, patch-equivalent or superseded, so the decision was
DROP: land nothing, delete the LAND doc.

Re-assessed 2026-12-14, when the integrator re-filed the LAND doc
(the branch had gained a 4th commit, 9e74e78b8, and was then 4 commits
ahead of the same merge-base, ~10363 behind master). The decision is
DROP again, now covering all four commits; see the 4th bullet below.

Re-assessed a second time 2026-12-16, when the integrator re-filed the
LAND doc for the -2 branch (work/fix-rescue-gate-check-silentnoop-
lean-timeout-2, tip e60dc2bae — the SAME three commits the Dec-10 DROP
covered; the 4th commit 9e74e78b8 the sibling branch gained on Dec-14
is not on it). Re-verified against master (3b864ca4f): `git cherry
master <branch>` is still +, -, -, with the same readings as above —
10800/30000 bounds at HEAD, the EOF append at HEAD, footprint_kb and
DEFAULT_TIME_LIMIT_MIN at HEAD — and the branch's dangling-refs
baseline hunk is a stale Nov-2 snapshot (a 54-line file against
master's 187-line evolved baseline) that landing would regress.
Decision: DROP again; the new pin is fact 7 below.

Re-assessed a third time 2026-12-17, when the integrator re-filed the
LAND doc for the -3 branch (work/fix-rescue-gate-check-silentnoop-
lean-timeout-3, tip e60dc2bae — the SAME three commits the -2 DROP
covered; the doc landed at bugs/mid/ this time). Re-verified against
current master (4023a8b20): `git cherry master <branch>` is still +,
-, - with the same readings, and the parser fix's regression test was
run live both ways: with the EOF append removed the string-default
test fails under its 5 s alarm, with it (master's state) the whole
test_new_syntax_parsing.py file passes. Decision: DROP again; the new
pin is fact 8 below.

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
   * 9e74e78b8, "bugs: silentnoop job is red on master (multi-kind
     parameter has no compiled representation)" (added 2026-12-14,
     after the first DROP; its only file is a new bug doc claiming
     `parameter_rebound_to_one_container_kind_is_not_multi_kind`
     and `sorted_two_string_set_pinning` fail on master with a
     compiled-path "has no representation for that yet" refusal). That
     claim does not reproduce on master: both named cases PASS
     (2026-12-14, `python3 tools/memslot.py --gb 8 -- python3
     test_silent_noop_iter.py parameter_rebound_to_one_container_kind_is_not_multi_kind
     sorted_two_string_set_pinning` — 2 passed, 0 failed), consistent
     with 832bae35f (2026-12-11, whole file 28/28 on HEAD, job
     re-enabled). `git cherry master <branch>` marks it `+` only
     because the bug doc is new; landing it would file a false open
     bug, so DROP it with the rest. (The run that produced the claim
     was made in the rescue branch's stale Nov-2-based tree, not on
     master.)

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
6. the bug doc 9e74e78b8 tried to file (the claimed multi-kind
   parameter failure) is not on master — both cases it names are
   still in test_silent_noop_iter.py and pass there, so there is no
   open bug for that doc to track. (If a multi-kind parameter refusal
   recurs, re-file it then, with a fresh repro on master.)
7. the -2 branch's LAND doc (work/fix-rescue-gate-check-silentnoop-
   lean-timeout-2's, filed 2026-12-16) stays deleted too — the -2
   branch carries the same three commits the Dec-10 DROP covered and
   was re-filed 2026-12-16, so it was dropped for the same reasons;
   its existence means "the decision is pending";
8. the -3 branch's LAND doc (work/fix-rescue-gate-check-silentnoop-
   lean-timeout-3's, filed 2026-12-17 at bugs/mid/) stays deleted
   too — the -3 branch carries the same three commits the -2 DROP
   covered and was re-filed 2026-12-17, so it was dropped for the
   same reasons; its existence means "the decision is pending".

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
        'All four branch commits are on master, patch-equivalent, '
        'superseded, or (9e74e78b8) not reproducing on master (see the '
        'docstring), and belong to the drop commit, not the tree')


def test_land_doc_2_is_deleted():
    doc = os.path.join(HERE, 'bugs', 'LAND-fix-rescue-gate-check-'
                       'silentnoop-lean-timeout-2' + '.md')  # deliberate: pins that this doc stays deleted
    assert not os.path.exists(doc), (
        'the -2 LAND doc exists — the DROP decision for '
        'work/fix-rescue-gate-check-silentnoop-lean-timeout-2 (tip '
        'e60dc2bae, the same three commits the Dec-10 DROP covered) is '
        'undone; all three are on master, patch-equivalent or '
        'superseded (see the docstring), and belong to the drop commit, '
        'not the tree')


def test_land_doc_3_is_deleted():
    doc = os.path.join(HERE, 'bugs', 'mid', 'LAND-fix-rescue-gate-check-'
                       'silentnoop-lean-timeout-3' + '.md')  # deliberate: pins that this doc stays deleted
    assert not os.path.exists(doc), (
        'the -3 LAND doc exists — the DROP decision for '
        'work/fix-rescue-gate-check-silentnoop-lean-timeout-3 (tip '
        'e60dc2bae, the same three commits the -2 DROP covered) is '
        'undone; all three are on master, patch-equivalent or '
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


def test_parameter_rebound_bug_doc_is_not_landed():
    doc = os.path.join(HERE, 'bugs',
                       'GATE_check_silentnoop_parameter_rebound_'
                       'container_kind' + '.md')  # deliberate: pins that the unlanded claim's doc stays off master
    assert not os.path.exists(doc), (
        'the bug doc 9e74e78b8 filed exists — its two named cases '
        'passed on master when re-run (2026-12-14), so landing it '
        'would leave a false open bug in the queue')


def test_silentnoop_named_cases_still_present():
    src = _read('test_silent_noop_iter.py')
    for name in ('parameter_rebound_to_one_container_kind_is_not_'
                 'multi_kind', 'sorted_two_string_set_pinning'):
        assert "@case('" + name + "')" in src, (
            f'the silentnoop case {name!r} is gone from '
            'test_silent_noop_iter.py — the re-assessment that dropped '
            '9e74e78b8 rests on those cases passing on master, and '
            'deleting them would void that evidence silently')


def test_memcap_wall_clock_limit_is_on_master():
    src = _read(os.path.join('tools', 'memcap.py'))
    assert 'DEFAULT_TIME_LIMIT_MIN' in src, (
        'memcap lost the wall-clock limit 261b6690a added after the '
        'branch — that later commit is precisely why landing e60dc2bae '
        'wholesale would regress master')


if __name__ == '__main__':
    tests = (test_land_doc_is_deleted,
             test_land_doc_2_is_deleted,
             test_land_doc_3_is_deleted,
             test_original_gate_doc_is_not_resurrected,
             test_lean_library_bounds_docstring_matches_code,
             test_parser_bracket_default_sub_stream_terminates_with_eof,
             test_string_default_regression_test_is_on_master,
             test_procrun_measures_phys_footprint,
             test_procrun_footprint_tests_are_on_master,
             test_parameter_rebound_bug_doc_is_not_landed,
             test_silentnoop_named_cases_still_present,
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
