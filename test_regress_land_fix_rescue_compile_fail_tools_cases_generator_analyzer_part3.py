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
4. The branch later gained a second commit, dc810d148 ("codegen: lower
   the str()/repr() None guard as GIMPLE control flow, not a C ternary"),
   and the LAND doc was re-filed for the two-commit tip. That commit is
   also already on master in evolved form: b00e6669e landed the same fix
   as `_select_val` in emit_resolve.py (branch-based, with zero-arg
   callable arms so the user dunder stays lazy inside its block) instead
   of the branch's narrower `_select_call_or_val`, plus a larger
   test_paren_ternary_gimple_operand.py covering both the str and repr
   fixtures. Master's `user_dunder_repr_call` has since grown an
   `owned` arm the branch version lacks. `git merge-tree` of the branch
   conflicts in emit_resolve.py and calls_shared.py exactly where
   master's superset sits. DROP again: nothing to land.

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
   test_new_syntax_parsing.py;
5. the str()/repr() None guard still lowers as GIMPLE control flow via
   `_select_val` (dc810d148, landed as b00e6669e), with the dunder call
   lazy, and its regression test is still in
   test_paren_ternary_gimple_operand.py.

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
            'is undone. Its commits are already on master: 700972565 '
            'patch-equivalent (eb4bffb82) and dc810d148 in evolved form '
            '(b00e6669e)' % '/'.join(sub + ('…',)))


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


def test_str_repr_none_guard_is_control_flow_on_master():
    # dc810d148 on the branch, landed on master as b00e6669e in the more
    # general `_select_val` form: callable arms are invoked inside their
    # branch, which is what keeps the user dunder call lazy.
    resolve = _read('mojo/backend_gimple/emit_resolve.py')
    assert 'def _select_val(gen, ctype: str, cond_ctype: str, cond_val: str, then_val, else_val)' in resolve, (
        'the branch-based `_select_val` is gone from emit_resolve.py: the '
        'str()/repr() None guard (dc810d148, landed as b00e6669e) regressed '
        'to relying on a ternary gcc -fgimple rejects')
    assert 'then_val() if callable(then_val) else then_val' in resolve, (
        'the lazy callable-arm form of `_select_val` is gone from '
        'emit_resolve.py: a user __str__/__repr__ would run even for a '
        'NULL receiver')
    calls = _read('mojo/middle/calls_shared.py')
    m = re.search(r"def user_dunder_repr_call\(gen.*?(?=\ndef |\Z)", calls, re.S)
    assert m is not None, 'user_dunder_repr_call is gone from calls_shared.py'
    body = m.group(0)
    assert "gen._select_val('char *', ctype, _local," in body, (
        'user_dunder_repr_call no longer selects via `_select_val` in '
        'calls_shared.py: the parenthesized-ternary guard '
        '(dc810d148, landed as b00e6669e) regressed')
    assert '({_local} ?' not in body, (
        'user_dunder_repr_call emits the parenthesized conditional '
        '(_local ? … : …) again in calls_shared.py — gcc -fgimple rejects '
        'it in a __GIMPLE body (dc810d148, landed as b00e6669e)')
    src = _read('test_paren_ternary_gimple_operand.py')
    assert 'def test_paren_ternary_gimple_operand():' in src, (
        'the str/repr None-guard regression test is gone from '
        'test_paren_ternary_gimple_operand.py')
    assert 'SRC_STR' in src and 'SRC_REPR' in src, (
        'test_paren_ternary_gimple_operand.py no longer covers both the '
        'str and repr fixtures')


if __name__ == '__main__':
    tests = (test_parent_land_doc_is_deleted,
             test_nested_land_doc_is_deleted,
             test_bracket_default_eof_termination_is_on_master,
             test_string_default_hang_regression_is_on_master,
             test_str_repr_none_guard_is_control_flow_on_master)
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
