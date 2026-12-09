#!/usr/bin/env python3
"""Regression pin for the ADAPT decision on the rescue branch
`work/fix-rescue-test-modcache-in-tu-instantiation-generic-source`
(tip b25cfc0f0, also saved as refs/archive/work/fix-rescue-test-
modcache-in-tu-instantiation-generic-source; 3 commits ahead of its
merge-base, assessed against current master).

The branch carried three commits. Assessed on master (HEAD at the
assessment):

   * dbb83f925, "parser: terminate a bracket-default sub-stream with
     EOF" (a bracket-parameter default ending in a STRING left the
     implicit-concatenation loop in `_parse_primary` spinning forever:
     ~35 GB of footprint, 90 GB of swap) — `git cherry master <branch>`
     marks it `-`, patch-equivalent already in master. It landed as
     d7067e347 with the identical fire_compiler.py hunk PLUS the 5 s
     alarm regression test that the branch lacked
     (test_new_syntax_parsing.py::
     test_string_default_ends_its_sub_stream). Present at HEAD inside
     `_parse_bracket_param_default`.
   * 87a265f74, "memcap/memslot: measure phys_footprint, not RSS"
     (macOS compresses and swaps cold dirty pages out of RSS, so no RSS
     ceiling ever fired) — also marked `-` by `git cherry`; normalised
     patch identical to 342c6c93c on master, carrying the same
     test_procrun.py footprint tests. Master has since extended both
     files, so landing the branch tip would regress them.
   * b25cfc0f0, "test_module_cache: _G fake borrows the real
     _generic_source_text" — marked `+` by `git cherry`: NOT
     patch-equivalent. Master fixed the same whole-file abort
     (AttributeError: '_G' object has no attribute
     '_generic_source_text', which silently skipped every test after
     test_in_tu_instantiation) a different way, in eb1ea7319: a
     hand-written copy of the helper inside the fake `_G`
     class. That copy satisfies the contract for paths that exist on
     disk, which is all that test passes, but it is a second
     implementation of `GimpleGen._generic_source_text` — and drift
     between the fake and the real helper is exactly how the abort
     happened (ac924a1ef made elab_intu._module_src read through the
     real helper; the fake was never updated). The branch's version
     borrows the real method (`_generic_source_text =
     GimpleGen._generic_source_text`), so it cannot drift again, and
     it inherits the real contract, including answering _source_text
     for the file being compiled from memory. `_module_src` already
     catches OSError, so the real helper's raise-on-missing-path is
     equivalent to the copy's '' there.

Decision: ADAPT. Land only b25cfc0f0's hunk, rewritten against
today's master (replace the hand-written copy in the fake with the
borrowed method), delete the LAND doc, and leave the two already-
landed commits alone. The original bug's own doc
(TEST_modcache_in_tu_instantiation_generic_source_text (deleted))
was already deleted by eb1ea7319 on master and stays deleted; this
decision does not resurrect it.

This pin holds the decision's end-state facts, so a red means the
ADAPT was wrong in a way worth re-deciding:

1. the LAND doc stays deleted — its existence means "the decision is
   pending"; this test FAILED while the doc was in the tree and
   passes from the adapt commit (its own commit);
2. the parser's bracket-default sub-stream still terminates with an
   EOF token inside `_parse_bracket_param_default` (dbb83f925's fix,
   on master as d7067e347), and its string-default regression test
   is still in test_new_syntax_parsing.py;
3. procrun still measures phys_footprint via proc_pid_rusage
   (87a265f74's fix, on master as 342c6c93c), and its footprint tests
   are still in test_procrun.py;
4. the fake `_G` in test_module_cache.py::test_in_tu_instantiation
   BORROWS `GimpleGen._generic_source_text` (an assignment in the
   class body) and carries no hand-written copy of it, AND the real
   helper honors the in-memory `_source_text` contract the fake now
   inherits — a hand copy reading from disk returns the wrong text
   for a module compiled from memory. This check FAILED before the
   adapt commit (the fake carried the hand-written copy) and passes
   after.

Named for the per-bug pin family (test_suite.py's _DECLARED_BY_RULE),
so it runs by `python3
test_regress_land_fix_rescue_test_modcache_in_tu.py` without a suite
registration.
"""
import ast
import os
import re
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))

# The sentence the fix added inside _parse_bracket_param_default
# (d7067e347 on master).
PARSER_EOF_MARKER = "The span is a sub-stream: terminate it with an EOF token"


def _read(relpath):
    with open(os.path.join(HERE, relpath), encoding='utf-8') as f:
        return f.read()


def test_land_doc_is_deleted():
    doc = os.path.join(HERE, 'bugs', 'LAND-fix-rescue-test-modcache-in-tu-instantiation-generic-source.md')  # deliberate: pins that this doc stays deleted
    assert not os.path.exists(doc), (
        'the land doc exists — the ADAPT decision for '
        'work/fix-rescue-test-modcache-in-tu-instantiation-generic-source '
        'is undone. The branch belongs to the adapt commit, not the tree')


def test_parser_bracket_default_sub_stream_terminates_with_eof():
    src = _read('fire_compiler.py')
    m = re.search(r"def _parse_bracket_param_default\(self\):.*?(?=\n    def )",
                  src, re.S)
    assert m is not None, (
        '_parse_bracket_param_default is gone from fire_compiler.py')
    assert PARSER_EOF_MARKER in m.group(0), (
        'the bracket-default sub-stream no longer ends in an EOF token — '
        'the pre-fix `_parse_primary` loop spins forever on a STRING-ending '
        'default (dbb83f925, landed as d7067e347)')
    assert 'test_string_default_ends_its_sub_stream' in _read(
        'test_new_syntax_parsing.py'), (
        'the string-default regression test that landed with d7067e347 '
        'is gone from test_new_syntax_parsing.py')


def test_procrun_measures_phys_footprint():
    src = _read('tools/procrun.py')
    assert 'def footprint_kb(' in src, (
        'tools/procrun.py no longer carries footprint_kb — memcap/memslot '
        'would read RSS again, which macOS compresses and swaps out of '
        'sight (87a265f74, landed as 342c6c93c)')
    assert 'proc_pid_rusage' in src, (
        'footprint without proc_pid_rusage: the libproc read and its '
        'None-never-0 fallback discipline are documented in procrun.py')
    assert 'test_footprint_kb_sees_a_live_allocation' in _read(
        'test_procrun.py'), (
        'the footprint regression tests that landed with 342c6c93c are '
        'gone from test_procrun.py')


def _fake_G_class_node():
    """The class node of the fake `_G` in test_in_tu_instantiation."""
    tree = ast.parse(_read('test_module_cache.py'))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and \
                node.name == 'test_in_tu_instantiation':
            for sub in ast.walk(node):
                if isinstance(sub, ast.ClassDef) and sub.name == '_G':
                    return sub
    raise AssertionError(
        'no fake _G class found in test_in_tu_instantiation '
        '(test_module_cache.py) — the in-TU instantiation test lost '
        'the fake elab_intu._protocol_only_overloads drives')


def test_fake_G_borrows_the_real_generic_source_text():
    cls = _fake_G_class_node()
    borrowed = False
    for stmt in cls.body:
        if isinstance(stmt, ast.FunctionDef) and \
                stmt.name == '_generic_source_text':
            raise AssertionError(
                'the fake _G carries a HAND-WRITTEN _generic_source_text '
                'again — a second implementation of '
                'GimpleGen._generic_source_text, which is how the '
                'whole-file AttributeError abort happened when '
                'ac924a1ef changed the real helper and the fake was '
                'never updated (eb1ea7319 planted the copy; '
                'b25cfc0f0 replaced it with the borrowed method)')
        if isinstance(stmt, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == '_generic_source_text'
                for t in stmt.targets):
            value = stmt.value
            assert isinstance(value, ast.Attribute) and \
                value.attr == '_generic_source_text' and \
                isinstance(value.value, ast.Name) and \
                value.value.id == 'GimpleGen', (
                    'the fake _G assigns _generic_source_text something '
                    'other than GimpleGen._generic_source_text')
            borrowed = True
    assert borrowed, (
        'the fake _G does not borrow GimpleGen._generic_source_text — '
        'the ADAPT of b25cfc0f0 is undone and the fake can drift from '
        'the generator\'s contract again')


def test_real_generic_source_text_honors_in_memory_source():
    """The contract the borrowed fake inherits, and a hand copy misses:
    for the file being compiled, `_source_text` (the text the parser
    consumed) is the authority, even when the path does not exist on
    disk — elab_intu reaches this through _module_src for every
    in-TU instantiation."""
    from gimple_codegen import GimpleGen
    fake_self = types.SimpleNamespace(
        _current_filename='/nonexistent/module_being_compiled.mojo',
        _source_text='IN-MEMORY SOURCE')
    text = GimpleGen._generic_source_text(
        fake_self, '/nonexistent/module_being_compiled.mojo')
    assert text == 'IN-MEMORY SOURCE', (
        f'the real helper returned {text!r} for the in-memory module — '
        'a fake borrowing it would inherit the wrong behavior')


if __name__ == '__main__':
    tests = (test_land_doc_is_deleted,
             test_parser_bracket_default_sub_stream_terminates_with_eof,
             test_procrun_measures_phys_footprint,
             test_fake_G_borrows_the_real_generic_source_text,
             test_real_generic_source_text_honors_in_memory_source)
    failures = 0
    for fn in tests:
        try:
            fn()
            print(f'PASS  {fn.__name__}')
        except AssertionError as e:
            failures += 1
            print(f'FAIL  {fn.__name__}: {e}')
    print(f'\n{len(tests) - failures} passed, {failures} failed, '
          f'{len(tests)} checks')
    sys.exit(1 if failures else 0)
