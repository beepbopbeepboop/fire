"""Regression test: bootstrap-stage2-dumps items are not red per-item.

The fanout depends on `bootstrap-stage2-cc` (gcc over the stage1 closure).
At `c0182fd3` that producer was disabled, so `stage2/mojo` was never built,
and before the scheduler fix (`416ed660c`) a disabled dependency counted as
satisfied, so all fifty fanout items ran against the missing binary and died
in a second on `FileNotFoundError: './mojo'` — one red producer filed as
fifty per-item docs (`bootstrap_test_edge_cases.mojo`,
`bootstrap_test_classes.mojo`, `bootstrap_test_expressions.mojo`, ...).

`54a69ed1c` (2026-11-29) lifted the producer's `disabled=` marker so the
bootstrap chain runs under the gate (the t-print pin was updated there;
this pin was missed and kept asserting the old state). The fanout itself
now carries `disabled='bugs/gate-bootstrap-stage2-dumps.md'`: that parent
doc records `bootstrap_test_classes.mojo` dumping with exit 0 under a
hand-built stage2 binary, and the remaining blockers are whole-fanout
ones, not this item. So the item today is covered by the fanout's own
DISABLED state, and is not red. (2026-12-13: the stage1 closure is stub-
free and stage2-cc links again, but the fanout's fire.py/myinterpreter.py
items still fail in the compiled binary -- see the parent doc's Status.)

This pins the resolved state on the REAL registry, without spawning
anything: the fanout still depends on the (enabled) producer, the fanout
itself is disabled under its parent doc — the switch — a disabled dep is
not a satisfied dep (so a doc'd-off producer blocks the fanout rather
than releasing it into a missing binary), and the per-item docs that
were cleared are gone. The mechanism itself — a dependent, and every
item of a fanout dependent, SKIPs naming the doc — is pinned on a
synthetic registry by
`test_suite.py::test_a_disabled_test_is_registered_but_never_runs`; this
file is the estate half, so it names the real edges rather than a Sandbox.

Adding a per-item doc for this fanout is not a fix: the item's red is the
fanout's, tracked by the parent doc above. When one is cleared, add it
to DELETED_DOCS so the deletion cannot be undone silently.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'tools'))
import suite


PRODUCER = 'bootstrap-stage2-cc'
FANOUT = 'bootstrap-stage2-dumps'
# The fanout's own switch: while this parent doc is open the whole fanout
# (this item included) is DISABLED and reserves 0, so no per-item red exists.
FANOUT_DOC = 'bugs/gate-bootstrap-stage2-dumps.md'

# Per-item gate docs this fanout produced at c0182fd3 and that are now
# deleted: the item was never the bug — first the disabled producer was,
# now the disabled fanout above is. Each entry is asserted absent, so a
# re-filed doc fails here rather than resurrecting the work.
# CLASSES_DOC went with 09a257631 and EDGE_CASES_DOC with 2ebe6dd74
# (review a8a3eff1c): the same cascade, one per-item duplicate each.
CLASSES_DOC = 'bugs/gate-bootstrap-stage2-dumps:bootstrap_test_classes.mojo.md'
EDGE_CASES_DOC = 'bugs/gate-bootstrap-stage2-dumps:bootstrap_test_edge_cases.mojo.md'
# VALIDATE_DOC went with 8d5b63bb1: the same cascade. The dead branch
# (6941eb4e8, work-7804) only corrected that per-item doc and filed the
# gate-ledger doc whose defects master fixed in 92a4f6560/314030a12 (docs
# deleted as fixed in 970fa2acd); c274bbb3e DROPped the branch itself.
VALIDATE_DOC = 'bugs/gate-bootstrap-stage2-dumps:bootstrap-validate.mojo.md'
# FIRE_MAIN_DOC (2026-12-12): the rescue of
# work/fix-proof-fix-gate-bootstrap-stage2-dumps-fire-main-py carries one
# commit, and it is only this doc's deletion — the doc was filed by the same
# c0182fd3 cascade and this tree's master lineage never took it, so the
# branch had nothing to add and the commit rebased away as a no-op. The item
# is the same shape as the four above, and its input is sound: the pin the
# gate runs (`test_bootstrap_stage2_dumps_t_print.py`) executes the reference
# dump for it — four non-empty artifacts, `_gimple_main` and `mojo_get_argv`
# in the `.ci` — so a per-item doc for it is never a red.
FIRE_MAIN_DOC = 'bugs/gate-bootstrap-stage2-dumps:fire_main.py.md'

DELETED_DOCS = [
    'bugs/gate-bootstrap-stage2-dumps:bootstrap_test_expressions.mojo.md',
    CLASSES_DOC,
    EDGE_CASES_DOC,
    VALIDATE_DOC,
    FIRE_MAIN_DOC,
]

# A land doc is a question ("should this branch land?"); answering DROP deletes
# the question. The branch `work/fix-gate-bootstrap-stage2-dumps-bootstrap-
# test-classes-mojo` only added a Status section to the per-item doc above,
# which master had already deleted as the producer's duplicate: it cannot merge
# (modify/delete) and has nothing left to land. Pinned absent so a re-filed land
# doc fails here instead of dispatching another worker at the same dead branch.
# (A 2026-12-08 rescue rebase onto master hit exactly this modify/delete
# conflict and dropped the commit; what remained was this pin, stale since
# the producer's marker was lifted, which this file now updates.)
DROPPED_LAND_DOCS = [
    # Deliberate citation of a deleted doc: this list pins its absence.
    'bugs/LAND-bootstrap-stage2-dumps-bootstrap-test-classes-mojo.md',  # deleted
    # Same shape, 2026-12-09: the rescue branch
    # work/fix-rescue-bootstrap-stage2-dumps-bootstrap-test-edge-cases carries
    # one commit (e396cfd22) that only appends a Status section to
    # EDGE_CASES_DOC, which master had already deleted as the producer's
    # cascade: modify/delete, nothing left to land. The branch's diagnosis is
    # what the parent fanout doc and the pins in this file already carry.
    'bugs/LAND-fix-rescue-bootstrap-stage2-dumps-bootstrap-test-edge-cases.md',  # deleted
    # Same shape: c274bbb3e DROPped work/fix-gate-bootstrap-stage2-dumps-
    # bootstrap-validate-mojo (6941eb4e8) — its per-item doc was already
    # deleted by 8d5b63bb1 and its ledger findings already lived in better
    # docs on master, so there was nothing left to land.
    'bugs/LAND-bootstrap-stage2-dumps-bootstrap-validate-mojo.md',  # deleted
    # Same shape, 2026-12-11: the rescue branch
    # work/fix-rescue-bootstrap-stage2-dumps-bootstrap-test-expressions
    # (archive tip 4f58b24a6) carries three commits. The first two add then
    # delete the gate-ledger doc SUITE_ledger_fanout_item_reported_as_disabled
    # (net zero; 95eac62f3 already DROPped that two-commit version, the fix
    # being on master). The third files
    # gate-bootstrap-stage2-dumps-skip-pin-stale.md, claiming this test fails
    # 2 of 5 pinning a disabled producer — but 74dbd130f already rewrote this
    # pin to the enabled producer / disabled fanout, and the test passes 5/5.
    # The per-item expressions doc is already in DELETED_DOCS above.
    'bugs/LAND-fix-rescue-bootstrap-stage2-dumps-bootstrap-test-expressions.md',  # deleted
    # 2026-12-16, the decorator rescue branch
    # work/fix-rescue-compile-fail-decorator-application-dropped (archive tip
    # 85f6bd8ed, from dead attempt work/bug-mid-compile-fail-decorator-
    # applicati): DROPped, all three of its commits already on master — the
    # decorator fix d07f95614 superseded by master's own (ae0e27176 CastExpr
    # rebinding; 9bc7f1043 then extended coverage to @mod.deco / factory /
    # stacked / dotted-package, with the superset test
    # test_decorator_from_an_imported_module_is_applied_at_runtime whose
    # 'from-import' case IS the branch's scenario — it passes on master,
    # verified 2026-12-16), and the parser EOF fix a60e22d79 / phys_footprint
    # measurement 85f6bd8ed are patch-equivalent on master (git cherry).
    # This doc was re-filed 2026-12-11 and 2026-12-16 because both earlier
    # deletions' subjects lacked the DROP control.dropped_branches() keys on,
    # so the tip was never recorded terminal; the DROP commit's subject
    # carries it, and this pin is the test-side backstop.
    'bugs/LAND-fix-rescue-compile-fail-decorator-application-dropped.md',  # dropped
]


class TestBootstrapStage2DumpsSkip(unittest.TestCase):
    def setUp(self):
        self.fanout = suite.REGISTRY.get(FANOUT)
        self.assertTrue(self.fanout is not None, '%s not registered' % FANOUT)
        self.producer = suite.REGISTRY.get(PRODUCER)
        self.assertTrue(self.producer is not None, '%s not registered' % PRODUCER)

    def test_fanout_depends_on_enabled_producer_and_is_disabled_itself(self):
        """Producer enabled (54a69ed1c); the fanout is the disabled job.

        The fanout must still depend on the producer, so it can only run
        after stage2/mojo is built. The producer's marker was lifted to
        run the bootstrap chain under the gate — the same fact
        `test_bootstrap_stage2_dumps_t_print.py` pins for its item. What
        keeps every item off the gate today is the fanout's own marker,
        whose switch is the parent doc: deleting that doc (the fix for
        the whole-fanout blockers it records) turns the fanout back on.
        """
        self.assertIn(PRODUCER, self.fanout.deps,
                      '%s must depend on %s' % (FANOUT, PRODUCER))
        self.assertFalse(
            suite.is_disabled(self.producer),
            '%s must not carry a disabled marker (lifted by 54a69ed1c)'
            % PRODUCER)
        self.assertTrue(suite.is_disabled(self.fanout),
                        '%s must stay disabled under its parent doc' % FANOUT)
        self.assertEqual(self.fanout.disabled, FANOUT_DOC,
                         'the parent doc is the fanout\'s switch')
        self.assertTrue(os.path.exists(os.path.join(HERE, FANOUT_DOC)),
                        '%s must exist while the fanout is disabled'
                        % FANOUT_DOC)
        self.assertIn(FANOUT_DOC, suite.disabled_reason(self.fanout))

    def test_a_disabled_producer_is_not_a_satisfied_dependency(self):
        """`DISABLED` is not a verdict a dependent can run on.

        This is the root cause: with `DISABLED` in `DEP_SATISFIED` the scheduler
        read the doc'd-off producer as satisfied and released all fifty items
        into a `stage2/mojo` that was never built.
        """
        self.assertNotIn(suite.DISABLED, suite.DEP_SATISFIED)
        blocked = {d: suite.DISABLED for d in self.fanout.deps}
        self.assertFalse(all(blocked[d] in suite.DEP_SATISFIED
                             for d in self.fanout.deps),
                         'a disabled producer would satisfy the fanout')
        detail = suite.dep_block_detail(self.fanout.deps, blocked)
        self.assertIn('dependency is disabled: %s' % PRODUCER, detail)
        # No doc is asserted in `detail`: the producer is enabled today,
        # so it has no switch doc to name. That a doc'd-off dep's skip
        # names its doc is pinned on a synthetic registry by
        # test_suite.py::test_a_disabled_test_is_registered_but_never_runs.

    def test_every_fanout_item_is_in_the_fanout_corpus(self):
        """A fanout expands per item, so the item is the unit that must be covered."""
        items = list(self.fanout.items() if callable(self.fanout.items)
                     else self.fanout.items)
        self.assertGreater(len(items), 10,
                           'the fanout must still be the fifty-file corpus')
        # `bootstrap_test_classes.mojo` is the item this file was extended for;
        # `bootstrap_test_edge_cases.mojo` the one it landed for;
        # `bootstrap-validate.mojo` the one pinned here (its own source-list
        # defect is pinned by test_bootstrap_validate_source_list_regress.py).
        # `t_print.mojo` and `fire_main.py` are the registered gate pin's
        # (`test_bootstrap_stage2_dumps_t_print.py`); both are one file of the
        # fanout and neither may drop out of the corpus.
        for item in ('bootstrap_test_classes.mojo',
                     'bootstrap_test_edge_cases.mojo',
                     'bootstrap-validate.mojo',
                     't_print.mojo',
                     'fire_main.py'):
            self.assertIn(item, items, '%s must be one of the fanout items' % item)

    def test_the_cleared_item_docs_stay_deleted(self):
        """A per-item doc here claims an item defect that does not exist."""
        for doc in DELETED_DOCS:
            self.assertFalse(
                os.path.exists(os.path.join(HERE, doc)),
                '%s still exists: the job is wrongly documented as red' % doc)

    def test_dropped_land_docs_stay_dropped(self):
        """A DROP leaves no land doc; re-filing it re-asks a settled question."""
        for doc in DROPPED_LAND_DOCS:
            self.assertFalse(
                os.path.exists(os.path.join(HERE, doc)),
                '%s exists: the branch it assesses was dropped' % doc)
        # The branch's only edit was to this deleted per-item doc, which is what
        # makes the land doc obsolete rather than merely stale. If that file
        # ever comes back, the land question is a different one and this pin
        # should be re-read rather than silently satisfied.
        self.assertFalse(
            os.path.exists(os.path.join(HERE, CLASSES_DOC)),
            '%s exists: the dropped branch would have something to land'
            % CLASSES_DOC)
        self.assertFalse(
            os.path.exists(os.path.join(HERE, VALIDATE_DOC)),
            '%s exists: the dropped branch would have something to land'
            % VALIDATE_DOC)


if __name__ == '__main__':
    unittest.main()
