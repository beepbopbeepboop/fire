#!/usr/bin/env python3
"""Regression pin for the LAND decision on the finished branch
`work/fix-rescue-codegen-prelude-sort-is-not-resolved` (tip 692ba36a4,
also saved as refs/archive/work/fix-rescue-codegen-prelude-sort-is-not-resolved;
1 commit ahead of its merge-base 71dc8531f, which is 2 doc-only integrator
commits behind the master assessed here).

That branch carries no code and no tests: its one commit lands the bug doc
for the still-open prelude-`sort` defect, recording a rescue verdict on an
earlier branch (c1694baaa, whose code master's parallel implementation
superseded) and a measured next step. Assessed against current master:

* The branch's doc is NOT on master, and its finding is not recorded
  anywhere on master: with `List(length=5, fill=Scalar[DType.int8](3))` the
  bare `sort(p)` call still lowers to the honest stub, because
  `emit_resolve._list_ctor_fill_type` proves only numeric-literal fills, so
  the list's element type is unprovable (re-measured on this tree in link
  mode: stdout is the stub message followed by `5`). Proving the fill
  elaborates `sort`, but the `Span` instance then fails to link on
  `_conforms_to` from `Span.fill`'s `where` clause, which the struct
  instance path never evaluates. Dropping the doc would lose exactly that
  measurement; the doc's own next step (evaluate a struct method's `where`
  clause with the instance bindings and drop a disproved method, then land
  the `Scalar[X]` fill proof in the same commit) is still the next step.
* Master has NOT fixed the same problem differently in a way that makes
  the doc obsolete: `sort` IS registered in `_PRELUDE_GENERICS`
  (`std.builtin.sort`) and the plain-integer Done-when program
  (`List(length=3, fill=0)`, sort, print `p[0]`) runs the real sort and
  prints `1` (re-measured here in link mode) — but the `Scalar[...]` fill
  shape above still stubs, which is the doc's remaining subject. Several
  master code comments already cite this bug doc by name, so landing it
  also makes those citations resolve.
* The branch merges cleanly: it is based on 71dc8531f and master has only
  gained the two integrator doc commits since, neither touching the file
  it adds.

Decision: LAND the doc as written (plus today's re-verification entry),
delete the LAND doc per its own instruction, and leave the original bug
open under its own doc. This pin holds that decision's end-state facts, so
a red means the landing was wrong in a way worth re-deciding:

1. the LAND doc stays deleted — its existence means "the decision is
   pending"; this test FAILED while it was in the tree and passes from
   the landing commit;
2. the original bug doc is present and still records the two measured
   blockers (the `Scalar[X]` fill proof in `_list_ctor_fill_type`, and the
   `_conforms_to` link failure from `Span.fill`'s `where` clause);
3. `sort` stays registered as a prelude generic — the landed registration
   the doc's step (d) relies on.

Named for the per-bug pin family (test_suite.py's _DECLARED_BY_RULE), so
it runs by `python3 test_regress_land_fix_rescue_codegen_prelude_sort.py`
without a suite registration.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Split so this file does not itself cite the deleted doc by its full
# filename (the dangling-doc ratchet walks bare stems too); the parts are
# the LAND doc's name without its extension.
_LAND_STEM = 'LAND-fix-rescue-codegen-prelude-sort-is-not-resolved'
_BUG_DOC = os.path.join(
    HERE, 'bugs', 'CODEGEN_prelude_sort_is_not_resolved' + '.md')


def _read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def test_land_doc_is_deleted():
    doc = os.path.join(HERE, 'bugs', _LAND_STEM + '.md')
    assert not os.path.exists(doc), (
        'the LAND doc exists — the LAND decision for '
        'work/fix-rescue-codegen-prelude-sort-is-not-resolved is undone. '
        'Its branch (692ba36a4) landed its one doc on master in the '
        'landing commit; a resurrected LAND doc means the decision is '
        'pending again')


def test_original_bug_doc_is_present_with_its_blockers():
    assert os.path.exists(_BUG_DOC), (
        'the CODEGEN prelude-sort bug doc is missing — the landing commit '
        '692ba36a4 carried it onto master and nothing since should have '
        'deleted it while the bug is still open')
    src = _read(_BUG_DOC)
    assert '_list_ctor_fill_type' in src and 'Scalar[X]' in src, (
        'the bug doc no longer records the Scalar-fill proof gap in '
        '_list_ctor_fill_type — the measured reason the '
        'List(length=, fill=Scalar[...](...)) shape still stubs')
    assert '_conforms_to' in src and 'Span.fill' in src, (
        'the bug doc no longer records the _conforms_to link failure from '
        'Span.fill\'s where clause — the second measured blocker, which '
        'is why the fill proof must not land alone')


def test_sort_stays_a_registered_prelude_generic():
    import gimple_codegen
    registered = gimple_codegen.GimpleGen._PRELUDE_GENERICS.get('sort')
    assert registered == 'std.builtin.sort', (
        f"'sort' is no longer registered in _PRELUDE_GENERICS "
        f"(got {registered!r}) — the plain-integer prelude sort path "
        f"landed on master depends on it, and the bug doc's step (d) "
        f"assumes it")


if __name__ == '__main__':
    tests = (test_land_doc_is_deleted,
             test_original_bug_doc_is_present_with_its_blockers,
             test_sort_stays_a_registered_prelude_generic)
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
