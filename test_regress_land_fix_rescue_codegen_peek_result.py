#!/usr/bin/env python3
"""Regression pin for the DROP decision on the finished branch
`work/fix-rescue-codegen-peek-result-prints-raw-address` (tip ec2811f88,
also saved as refs/archive/work/fix-rescue-codegen-peek-result-prints-raw-address;
its LAND doc was deleted in the drop commit).

The rescued branch carried 2 commits ahead of master at its merge-base
edcdda146: the merge ec2811f88 itself and one code commit, 48ccf4099
"parser: terminate a bracket-default sub-stream with EOF (unbounded
memory growth)" (the same change as beb0cd12b on the sibling branch
work/bug-codegen-peek-result-prints-raw-addre). Assessed on current
master, that branch is obsolete twice over, so the decision was DROP:
land nothing, delete the LAND doc.

1. The branch's only code commit is already on master, patch-equivalent.
   `git cherry master <archive-ref>` marks 48ccf4099 `-`. It landed as
   eb4bffb82 with the identical 8 fire_compiler.py lines (the EOF append
   inside `_parse_bracket_param_default`) PLUS the regression test the
   branch commit lacked (`test_string_default_ends_its_sub_stream` in
   test_new_syntax_parsing.py, a 5 s alarm so a recurrence fails fast
   instead of consuming memory; the test has since grown on master).
   The branch contains no peek-printing code at all.

2. The original claimed bug (`print(it.peek())` printing a raw address;
   its doc was deleted by its fix) is fixed on master by 10478ea24
   "Fix peek() Optional[Pointer] printing raw address in compiled
   codegen": `print(it.peek())` now describes the Optional[Pointer]
   niche value as Optional(Some)/Optional(None) instead of printing
   the raw pointer word, recognised by peek's registered return type
   in mojo/backend_gimple/emit_infra.py. Its acceptance test
   test_peek_result_print_link.py is registered in tools/suite.py as
   reg-peek-result-print-link and passes on master.

This pin holds the decision's end-state facts, so a red means the DROP
was wrong in a way worth re-deciding:

1. the LAND doc stays deleted — this test FAILED while the doc was in
   the tree and passes from the drop commit (its own commit);
2. the original peek bug doc is not resurrected (deleted by 10478ea24);
3. the parser's bracket-default sub-stream still terminates with an EOF
   token inside `_parse_bracket_param_default` (48ccf4099's fix, on
   master as eb4bffb82), and its string-default regression test is
   still in test_new_syntax_parsing.py;
4. the peek fix is still in emit_infra.py, and its link regression
   test is still present and still registered, so the raw-address
   print cannot silently return.

Named for the per-bug pin family (test_suite.py's _DECLARED_BY_RULE),
so it runs by `python3 test_regress_land_fix_rescue_codegen_peek_result.py`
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
    # The queue has moved docs between bugs/ and bugs/mid/ (automation
    # resurrected this one under mid/), so pin both locations.
    for sub in (('bugs', 'LAND-fix-rescue-codegen-peek-result-prints-raw-address.md'),  # deliberate: pins that this doc stays deleted
                ('bugs', 'mid', 'LAND-fix-rescue-codegen-peek-result-prints-raw-address.md')):  # deliberate: pins that this doc stays deleted
        doc = os.path.join(HERE, *sub)
        assert not os.path.exists(doc), (
            'the LAND doc exists at %s — the DROP decision for '
            'work/fix-rescue-codegen-peek-result-prints-raw-address is undone. '
            'Its only code commit 48ccf4099 is patch-equivalent on master '
            '(eb4bffb82) and the original peek bug was fixed by 10478ea24'
            % os.path.join(*sub))


def test_original_peek_bug_doc_is_not_resurrected():
    for sub in (('bugs', 'CODEGEN_peek_result_prints_raw_address.md'),  # deliberate: these docs were deleted by the peek fix
                ('bugs', 'mid', 'CODEGEN_peek_result_prints_raw_address.md')):  # deliberate: these docs were deleted by the peek fix
        doc = os.path.join(HERE, *sub)
        assert not os.path.exists(doc), (
            'the original peek bug doc exists again at %s — it was deleted '
            'by 10478ea24 when the Optional[Pointer] print fix landed '
            'with test_peek_result_print_link.py' % '/'.join(sub))


def test_parser_bracket_default_sub_stream_terminates_with_eof():
    src = _read('fire_compiler.py')
    m = re.search(r"def _parse_bracket_param_default\(self\):.*?(?=\n    def )",
                  src, re.S)
    assert m is not None, (
        '_parse_bracket_param_default is gone from fire_compiler.py')
    assert PARSER_EOF_MARKER in m.group(0), (
        'the bracket-default sub-stream no longer ends in an EOF token — '
        'the pre-fix `_parse_primary` loop spins forever on a STRING-ending '
        'default (48ccf4099, landed as eb4bffb82)')


def test_string_default_regression_test_is_on_master():
    src = _read('test_new_syntax_parsing.py')
    assert 'def test_string_default_ends_its_sub_stream(' in src, (
        'the string-default regression test (5 s alarm) is gone from '
        'test_new_syntax_parsing.py — that test is the part of eb4bffb82 '
        'the dropped branch never carried')


def test_peek_fix_is_on_master():
    src = _read('mojo/backend_gimple/emit_infra.py')
    assert 'CODEGEN_peek_result_prints_raw_address' in src, (  # deliberate: the fix's own source comments carry this stem
        'emit_infra.py no longer carries the peek Optional[Pointer] print '
        'fix (10478ea24) — print(it.peek()) would print the raw pointer '
        'word as a decimal address again')


def test_peek_regression_test_is_present_and_registered():
    src = _read('test_peek_result_print_link.py')
    assert 'Optional(Some)' in src, (
        'test_peek_result_print_link.py no longer expects Optional(Some) '
        'for print(it.peek()) — the 10478ea24 acceptance test is gone')
    assert 'reg-peek-result-print-link' in _read('tools/suite.py'), (
        'reg-peek-result-print-link is no longer registered in '
        'tools/suite.py — the peek acceptance test (10478ea24) would '
        'stop running in the gate')


if __name__ == '__main__':
    tests = (test_land_doc_is_deleted,
             test_original_peek_bug_doc_is_not_resurrected,
             test_parser_bracket_default_sub_stream_terminates_with_eof,
             test_string_default_regression_test_is_on_master,
             test_peek_fix_is_on_master,
             test_peek_regression_test_is_present_and_registered)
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
