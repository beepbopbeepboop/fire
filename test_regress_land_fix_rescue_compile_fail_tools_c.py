#!/usr/bin/env python3
"""Regression pin for the DROP decision on the landed branch
`work/fix-rescue-compile-fail-tools-c-analyzer-c-common-scriptut-2`
(its LAND doc was deleted).

The doc asked whether the finished branch (tip a56990035, also saved as
refs/archive/work/fix-rescue-compile-fail-tools-c-analyzer-c-common-scriptut-2;
1 commit ahead of master at assessment) should land. That commit is
doc-only: it (re)files the closed scriptutil-build part4 bug (the doc
master deleted in d960ce50f) with a 2026-12-09 measurement claiming the
full `scriptutil.py` module build does not finish (11m08s, SIGXCPU,
~92k-line log, 200 blank-reason
`module load failed while registering imports:` lines). Assessed on
current master, the branch carries nothing master lacks, so the decision
was DROP: land nothing, delete the LAND doc.

   * The original work the rescue branch rescued,
     `work/bug-compile-fail-tools-c-analyzer-c-comm-4` (tip 3f70d2997),
     was already ADAPT-landed on master by 7a390fc2e ("yield from <opaque
     word local>` via `mojo_iter_word`, `yield from <module>.<gen>(...)`
     via `_generator_home_api`, zero-arg lambda as a tuple slot, `**dict`
     keyword binding for compiled generators), and d960ce50f then closed
     the part4 doc measuring the real `c_common/scriptutil.py` building
     (exit 0, 0.5 GB) with its NULL-string-in-tagged-word runtime fix.
     `git cherry master <original-branch>` marks its parser-EOF and
     memcap-phys_footprint commits `-` (patch-equivalent already on
     master). The branch's three regression tests are on master.
   * The rescue doc's Dec-09 build failure contradicts d960ce50f and the
     2026-12-05 c-analyzer closure measurement (0 errors in
     `c_common/*`; the remaining wall is that no Python stdlib module is
     compiled into a linked binary, tracked open in
     `bugs/xhard/CODEGEN_python_stdlib_closure_compilation.md`). The
     rescue doc itself reads the failure as import-closure cascade
     (200 blank-reason module-load failures from a scratch archive
     export) with generic, not scriptutil-specific, residuals — i.e. the
     stdlib-closure wall that doc already tracks. Resurrecting the
     deleted part4 doc would file a second doc for the same wall
     (one-doc-per-bug) and reopen a bug master closed with its
     acceptance build green.

This pin holds the decision's end-state facts, so a red means the DROP
was wrong in a way worth re-deciding:

1. the LAND doc stays deleted — its existence means "the decision is
   pending"; this test FAILED while the doc was in the tree and passes
   from the drop commit (its own commit);
2. the rescue branch's part4 doc is not resurrected at either of its
   spellings (`bugs/…-part4.md`, `bugs/mid/…-part4.md`);
3. the three branch regression tests are on master, and the landed
   generator-shape code (`mojo_iter_word` word-iterator yields,
   `_generator_home_api` module-qualified delegation) is still present;
4. the original branch's other two code commits are still on master
   (the bracket-default EOF termination in `fire_compiler.py`, and
   `footprint_kb` in `tools/procrun.py` — `git cherry` marks both `-`);
5. the still-open stdlib-closure wall the rescue measurement actually
   hit stays tracked by
   `bugs/xhard/CODEGEN_python_stdlib_closure_compilation.md`, untouched.

Named for the per-bug pin family (test_suite.py's _DECLARED_BY_RULE), so
it runs by `python3 test_regress_land_fix_rescue_compile_fail_tools_c.py`
without a suite registration.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _read(relpath):
    with open(os.path.join(HERE, relpath), encoding='utf-8') as f:
        return f.read()


def test_land_doc_is_deleted():
    doc = os.path.join(HERE, 'bugs', 'LAND-fix-rescue-compile-fail-tools-c-analyzer-c-common-scriptut-2.md')  # deliberate: pins that this doc stays deleted
    assert not os.path.exists(doc), (
        'the LAND doc exists — the DROP decision for '
        'work/fix-rescue-compile-fail-tools-c-analyzer-c-common-scriptut-2 '
        'is undone. The branch\'s only commit resurrects the part4 doc '
        'master closed in d960ce50f; it belongs to the drop commit, not '
        'the tree')


def test_part4_doc_is_not_resurrected():
    for sub in ((), ('mid',)):
        doc = os.path.join(HERE, 'bugs', *sub,
                           'COMPILE_FAIL_Tools_c-analyzer_c_common_scriptutil-part4.md')  # deliberate: pins that the deleted part4 doc stays deleted
        assert not os.path.exists(doc), (
            'the part4 doc exists again at bugs/%s — master deleted it '
            'in d960ce50f after measuring scriptutil.py building '
            '(exit 0); the rescue branch\'s Dec-09 scratch measurement '
            'is the stdlib-closure wall, tracked by '
            'CODEGEN_python_stdlib_closure_compilation' % '/'.join(sub + ('…',)))


def test_branch_regression_tests_are_on_master():
    for name in ('test_regress_scriptutil_generator_closure.py',
                 'test_regress_yield_from_module_generator.py',
                 'test_regress_yield_from_word_iterator.py'):
        assert os.path.isfile(os.path.join(HERE, name)), (
            'the branch test %s is gone from master — it landed with '
            '7a390fc2e and is the coverage for the generator shapes the '
            'original branch carried' % name)


def test_landed_generator_shape_code_is_present():
    assert 'mojo_iter_word' in _read(os.path.join('mojo', 'backend_gimple', 'cpp_core.py')), (
        'mojo_iter_word is gone from cpp_core.py — the landed '
        '`yield from <opaque word local>` lowering (7a390fc2e) is missing')
    assert '_generator_home_api' in _read(os.path.join('mojo', 'backend_gimple', 'module_gen.py')), (
        '_generator_home_api is gone from module_gen.py — the landed '
        '`yield from <module>.<gen>(...)` delegation (7a390fc2e) is '
        'missing')


def test_original_branch_code_commits_are_on_master():
    assert 'The span is a sub-stream: terminate it with an EOF token' in _read('fire_compiler.py'), (
        'the bracket-default EOF termination is gone from '
        'fire_compiler.py — the original branch\'s parser commit '
        '(86b23820a, `git cherry` `-` on master) regressed')
    assert 'def footprint_kb(' in _read(os.path.join('tools', 'procrun.py')), (
        'footprint_kb is gone from tools/procrun.py — the original '
        'branch\'s phys_footprint commit (3f70d2997, `git cherry` `-` '
        'on master) regressed')


def test_stdlib_closure_wall_stays_tracked():
    doc = os.path.join(HERE, 'bugs', 'hard', 'CODEGEN_python_stdlib_closure_compilation.md')  # deliberate: pins that the tracking doc stays
    assert os.path.isfile(doc), (
        'the stdlib-closure tracking doc is gone — the wall the rescue '
        'measurement actually hit (no Python stdlib module compiled '
        'into a linked binary) would be untracked')


if __name__ == '__main__':
    tests = (test_land_doc_is_deleted,
             test_part4_doc_is_not_resurrected,
             test_branch_regression_tests_are_on_master,
             test_landed_generator_shape_code_is_present,
             test_original_branch_code_commits_are_on_master,
             test_stdlib_closure_wall_stays_tracked)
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
