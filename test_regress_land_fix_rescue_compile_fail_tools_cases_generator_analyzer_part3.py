#!/usr/bin/env python3
"""Regression pin for the DROP decision chain ending at the finished branch
`work/bug-land-fix-rescue-compile-fail-tools-c` (tip b98309ea6, also saved
as refs/archive/work/bug-land-fix-rescue-compile-fail-tools-c), landed here
ADAPTED onto current master.

The chain, bottom up:

1. `work/fix-rescue-compile-fail-tools-cases-generator-analyzer-part3`
   (tip 700972565) carries one commit, "parser: terminate a
   bracket-default sub-stream with EOF". `git cherry master <that ref>`
   marks it `-`: patch-equivalent to master's eb4bffb82, the same EOF
   append in `_parse_bracket_param_default` (fire_compiler.py), plus the
   regression test the branch commit lacked. Nothing on that branch is
   missing from master.
2. b98309ea6 assessed that branch and decided DROP: land nothing, delete
   its LAND doc, and add this pin. The integrator could not land
   b98309ea6 as-is: master had meanwhile moved that LAND doc from
   `bugs/` to `bugs/mid/` (981d9eb64), so merging b98309ea6 is a
   rename/delete conflict (verified with `git merge-tree`). The
   integrator filed the parent LAND doc this pin also covers and said
   the doc is the work.
3. This commit is the ADAPT of b98309ea6 onto current master: the
   deletion lands at the doc's moved location, and this pin is
   strengthened to hold both decision docs deleted at either spelling.

Master already carries the hang regression (a 5 s alarm so a recurrence
fails fast instead of consuming memory): `string_default_does_not_hang_the_parser`
in test_new_syntax_parsing.py.

This pin holds the end-state facts, so a red means the DROP was wrong in a
way worth re-deciding:

1. the parent LAND doc stays deleted — this test FAILED while it was in
   the tree and passes from the landing commit;
2. the nested LAND doc stays deleted at both of its spellings;
3. the bracket-default EOF termination is still inside
   `_parse_bracket_param_default` in `fire_compiler.py`;
4. the string-default hang regression test is still in
   test_new_syntax_parsing.py.

Named for the per-bug pin family (test_suite.py's _DECLARED_BY_RULE), so
it runs by `python3 test_regress_land_fix_rescue_compile_fail_tools_cases_generator_analyzer_part3.py`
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


def test_parent_land_doc_is_deleted():
    doc = os.path.join(HERE, 'bugs', 'LAND-fix-rescue-compile-fail-tools-c.md')  # deliberate: pins that this doc stays deleted
    assert not os.path.exists(doc), (
        'the parent LAND doc exists: the landing decision for '
        'work/bug-land-fix-rescue-compile-fail-tools-c (ADAPT of its DROP '
        'commit b98309ea6) is undone. That branch carries nothing master '
        'lacks; its deletion intent applies at the nested doc\'s moved '
        'location')


def test_nested_land_doc_is_deleted():
    for sub in ((), ('mid',)):
        doc = os.path.join(HERE, 'bugs', *sub, 'LAND-fix-rescue-compile-fail-tools-cases-generator-analyzer-part3.md')  # deliberate: pins that this doc stays deleted
        assert not os.path.exists(doc), (
            'the nested LAND doc exists again at bugs/%s — the DROP '
            'decision for work/fix-rescue-compile-fail-tools-cases-generator-analyzer-part3 '
            'is undone. Its only commit 700972565 is patch-equivalent on '
            'master (eb4bffb82)' % '/'.join(sub + ('…',)))


def test_bracket_default_eof_termination_is_on_master():
    src = _read('fire_compiler.py')
    m = re.search(r"def _parse_bracket_param_default\(self\):.*?(?=\n    def )",
                  src, re.S)
    assert m is not None, (
        '_parse_bracket_param_default is gone from fire_compiler.py')
    body = m.group(0)
    assert PARSER_EOF_MARKER in body, (
        'the bracket-default sub-stream no longer ends in an EOF token — '
        'the pre-fix `_parse_primary` loop spins forever on a STRING-ending '
        'default (700972565, landed as eb4bffb82)')
    assert '_span.append(Token("EOF", "", line=_last.line, col=_last.col))' in body, (
        'the EOF append inside _parse_bracket_param_default is gone from '
        'fire_compiler.py — the branch commit 700972565 (on master as '
        'eb4bffb82) regressed')


def test_string_default_hang_regression_is_on_master():
    src = _read('test_new_syntax_parsing.py')
    assert 'def test_string_default_ends_its_sub_stream(' in src, (
        'the string-default regression test is gone from '
        'test_new_syntax_parsing.py: the bracket-default EOF fix has no coverage')
    assert 'string_default_does_not_hang_the_parser' in src, (
        'the string-default hang check is gone from '
        'test_new_syntax_parsing.py: the bracket-default EOF fix has no coverage')


if __name__ == '__main__':
    tests = (test_parent_land_doc_is_deleted,
             test_nested_land_doc_is_deleted,
             test_bracket_default_eof_termination_is_on_master,
             test_string_default_hang_regression_is_on_master)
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
