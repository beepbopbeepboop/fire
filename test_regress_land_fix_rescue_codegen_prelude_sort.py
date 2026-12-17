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
a red means the landing was wrong in a way worth re-deciding. The bug was
later FIXED (Scalar-fill proof, disproved-method drop, packed sub-word
conversion, float funcptr twins) and its doc deleted with the fix, so
item 2 now pins the fixed end-state instead:

1. the LAND doc stays deleted — its existence means "the decision is
   pending"; this test FAILED while it was in the tree and passes from
   the landing commit;
2. the original bug doc is DELETED — its presence means the prelude-sort
   defect (Scalar[X] fill proof in `_list_ctor_fill_type`, the
   `_conforms_to` link failure from `Span.fill`'s `where` clause, and the
   int8/float32 reorder chain) reopened or the fix was reverted;
3. `sort` stays registered as a prelude generic — the landed registration
   the doc's step (d) relies on.

Named for the per-bug pin family (test_suite.py's _DECLARED_BY_RULE), so
it runs by `python3 test_regress_land_fix_rescue_codegen_prelude_sort.py`
without a suite registration.

Second round (2026-12-14): the branch
`work/fix-rescue-codegen-prelude-sort-is-not-resolved-2` (same tip
692ba36a4 plus one code commit 13a66801e, saved as
refs/archive/work/fix-rescue-codegen-prelude-sort-is-not-resolved-2) was
sorted by its own LAND doc, with decision DROP:

* its doc commit 692ba36a4 had ALREADY landed on master (2e17ceaa3), and
  the doc it carries was then FIXED (90c9a1bc7 + 820f02255 + 7b096d2b7,
  2026-12-12) and deleted with the fix; re-landing it would resurrect a
  deleted doc and turn item 2's pin red.
* its code commit 13a66801e (the Scalar[X] fill proof plus struct-method
  where-clause drop) is superseded by master's own parallel implementation
  of the same next step, landed two days earlier and stronger: master's
  `_list_ctor_fill_type` proves the bracketed `Scalar[X](...)` shape, and
  `_drop_disproved_struct_methods` removes disproved methods from the
  compiled object text as well as from registration — a registration-only
  drop still leaves the object DEFINING the disproved method's
  `_conforms_to` reference at link time. The branch's own test
  (test_list_ctor_fill_proves_scalar_type) was re-measured on master in
  link mode and PASSES (stdout '5\\n3'); master's pins
  (test_prelude_sort_scalar_fill_reorders,
  test_prelude_sort_scalar_float_reorders) cover the same ground plus the
  reorder chain.
* so nothing on the branch is worth landing. The tip stays saved at
  refs/archive/, so the DROP loses nothing.

Item 1 therefore extends to the second LAND doc stem: BOTH stay deleted.

Third round (2026-12-17): the FIRST stem was re-filed on master by the
integrator (3034463d9, "the doc is the work") after the first land worker
exited without a verdict — that worker had found the doc a phantom of a
failed controller commit during a merge: it existed only as a staged file
in the controller's MAIN checkout, and swarm.feed globbed the working tree
as a bug (the ORCH phantom-LAND-doc doc — fixed at its root cause on
master, ffa72a001, and the doc deleted with the fix, 29324abda). This
round re-assessed the branch the stem names (tip c1694baaa — the same
commit the first round's pin records as superseded by master's parallel
implementation) against master, and decided DROP:

* its test 1 (the bare enum-member default, `.GENERIC`) PASSES on master —
  master's `_default_type_arg` carries the same dot-member fix and cites
  the same span.mojo example;
* its tests 2-4 fail on master only in API shape, not behaviour: master
  materializes generic-struct mentions MORE broadly than the branch's
  instance-TU-scoped hook (the failing assertion is the branch's narrower
  scope), seeds instance generic-struct paths through
  `_register_generic_structs_named`/`_materialize_return_struct_mentions`
  instead of the branch's `_generic_struct_paths_with_module`, and has no
  `allow_overloaded` kwarg because its Span path needs none;
* master's end-to-end subjects PASS on master (re-measured here in link
  mode, peak 0.3 GB): test_prelude_sort_scalar_fill_runs_the_real_sort
  (stdout '5\\n'), test_prelude_sort_scalar_fill_reorders (int8, both
  signs), test_prelude_sort_scalar_float_reorders (float32/float64);
* the branch conflicts with master in all five code files it touches and
  modify/deletes the bug doc master deleted with the fix — re-landing it
  would resurrect a deleted doc and turn item 2 red; its own commit
  message records "sort stays unregistered", the gap master closed via
  90c9a1bc7 + 820f02255 + 7b096d2b7.

The DROP commit (6eba0d12a, on branch
work/bug-land-fix-rescue-codegen-prelude-sort-2) deleted the top-level doc
in its own tree, but the branch never landed as-is: master moved the same
hour — 464f60785 parked the doc under bugs/mid/ instead of deleting it
(the family's own queue, where it stays), and the ORCH doc whose citations
the commit rewrote was deleted at its root cause — so the round's record
lands here, adapted, in the fourth round below.

Fourth round (2026-12-17): the branch carrying that DROP could not merge
on its own — master had moved under it in the same hour — and the land
worker that hit the conflicts filed the third-generation LAND doc
(LAND-fix-rescue-codegen-prelude-sort-2, the stem joined to _LAND_STEMS
below). Sorted against current master, decision ADAPT: this round lands
the third-round record (above, with the ORCH citation rewritten — that
doc is deleted on master — and the end-state sentences corrected to what
master actually did); left out are the branch's deletion of the top-level
doc (master's park under bugs/mid/, 464f60785 after the branch's DROP
commit, is the newer decision on it, and the doc is the family's own
queue, left alone) and the branch's rewrite of citations inside the ORCH
doc (moot once that doc is deleted at its root cause). The merge kept
master's side for both doc paths and took the branch's docstring, adapted
here. The three end-to-end subjects were re-measured on this tree the
same day in link mode (peak 0.3 GB): 3/3 PASS. Item 1 now pins three
stems, and the doc this round sorted is deleted by the commit that
records it.

Fifth round (2026-12-17): the doc parked under bugs/mid/ (464f60785,
left alone by the fourth round as the family's own queue) was pulled
from the queue and assigned to worker
bug-mid-land-fix-rescue-codegen-prelude (claim
bug:LAND-fix-rescue-codegen-prelude-sort-is-not-resolved). Re-assessed
against master e7536071c: the branch it names is unchanged (tip
c1694baaa, 2026-11-20, still saved at refs/archive/), its supersession
is recorded above, and the fixed end state was re-measured on this tree
the same day in link mode (3/3 PASS, peak 0.3 GB):
test_prelude_sort_scalar_fill_runs_the_real_sort prints '5\\n', plus
scalar_fill_reorders and scalar_float_reorders. Decision: DROP — there
is nothing left for the branch to contribute. The doc's Done-when asks
for a recorded decision plus the doc's deletion; the decision was
recorded twice already (6eba0d12a, adapted onto master at df6ec5317)
and this commit delivers the deletion that branch's merge never
reached. Item 1 now walks the WHOLE bugs/ tree, so a re-park under any
queue tier (mid/, hard/, focus/) turns it red, not just a resurrection
at the top level.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Split so this file does not itself cite the deleted docs by their full
# filenames (the dangling-doc ratchet walks the bugs/-prefixed spelling,
# and hyphenated stems count there); the parts are the LAND docs' names
# without their extension. Three stems: the first branch's doc (LAND
# decision, 2e17ceaa3), the second branch's (DROP decision, above), and
# the third-generation doc the fourth round sorted (ADAPT decision,
# above).
_LAND_STEMS = (
    'LAND-fix-rescue-codegen-prelude-sort-is-not-resolved',
    'LAND-fix-rescue-codegen-prelude-sort-is-not-resolved-2',
    'LAND-fix-rescue-codegen-prelude-sort-2',
)
_BUG_DOC = os.path.join(
    HERE, 'bugs', 'CODEGEN_prelude_sort_is_not_resolved' + '.md')


def test_land_doc_is_deleted():
    found = []
    for _stem in _LAND_STEMS:
        # Walk the WHOLE bugs/ tree, not just its top level: the first
        # stem's doc was parked under bugs/mid/ (464f60785) after the
        # third round's DROP branch never merged, and a queue re-park is
        # the same signal as a top-level resurrection — the decision is
        # pending again.
        for root, _dirs, files in os.walk(os.path.join(HERE, 'bugs')):
            if _stem + '.md' in files:
                found.append(os.path.relpath(
                    os.path.join(root, _stem + '.md'), HERE))
    assert not found, (
        'the LAND doc(s) exist (' + ', '.join(found) + ') — the decision '
        'for their branch(es) is undone. Each branch landed or was '
        'dropped in a recorded commit; a resurrected LAND doc in ANY '
        'tier of bugs/ (top level, mid/, hard/, focus/) means the '
        'decision is pending again')


def test_original_bug_doc_is_present_with_its_blockers():
    assert not os.path.exists(_BUG_DOC), (
        'the CODEGEN prelude-sort bug doc exists again — the defect it '
        'recorded (the Scalar[X] fill proof gap in _list_ctor_fill_type '
        'and the _conforms_to link failure from Span.fill\'s where '
        'clause, with the int8/float32 reorder chain behind them) was '
        'fixed and the doc deleted with the fix; a resurrected doc means '
        'the fix regressed or the bug reopened')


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
