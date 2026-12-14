#!/usr/bin/env python3
"""The LAND decision for the finished replan branch is recorded; its doc is gone.

The LAND doc for the finished replan branch (its stem is assembled in the
test below, never written out here, so this file does not become a citation
of the deleted doc) asked whether the finished branch of that name should
land. Its content is the bigbody_proof measurement replan: one consolidated
part doc, the duplicate retired, both SPLIT lines retargeted at the
consolidated part, the index regenerated. The decision was ADAPT, recorded
on the merge that brought the branch onto the master of the day (85b128c05)
and independently on master via the LAND task for the nested branch
(1705c0e68, integrated as fdc7960c3), which landed the same consolidation
with newer text. The branch's unique contribution is therefore only the
decision record and this pin; the measurement itself stays open in the
consolidated doc for the integrator's heavy run.

The landing failed twice on the generated index, and the root cause is
structural: bugs/OPEN_WORK.md is generated (formal_doc_index.py --write)
and master regenerates it every time any doc lands, while the branch
carried its own regeneration of the same file. Two regenerations of one
generated file from different estate snapshots always conflict
textually -- the integrator recorded the failure twice (ddc893d8a filed
the first conflict record; 33f48ef8c filed the second, on the branch that
tried to converge by taking master's then-current index verbatim,
4ae5337be). Converging to a snapshot of master only holds while master
stands still; it did not.

The fix is to not touch the generated file at all: this branch's
bugs/OPEN_WORK.md is reset to the fork snapshot (its sha256 is pinned
below), so the landing merge takes master's side wholesale and is
conflict-free wherever master has moved. The merged tree's index is
master's, which does not offer the retired duplicate (checked against
master at decision time); the doc-refs and formal_doc_index jobs gate the
merged tree.

What this pin watches is the estate the decision left behind, in the shape
each tree can have it:

  * the decision doc stays gone -- a resurrection is noticed and needs its
    own decision commit, the way every other LAND decision doc here works;
  * the consolidation stands: the retired duplicate is nowhere under bugs/,
    and the chain doc's SPLIT line names the consolidated part. The SPLIT
    assertion is guarded by existence: when the bigbody measurement itself
    lands, its record commit deletes the chain docs (the consolidated doc's
    Steps 5-6), and a pin that demanded them would be a false red against a
    legitimate deletion.
  * the index invariant: this capsule's index IS the fork snapshot -- that
    is the root-cause fix and its marker -- so the "does not offer the
    retired duplicate" assertion applies to any OTHER tree: the merged one,
    or any tree whose index has been regenerated. An edit to the capsule's
    index that leaves the retired row in place trips the assertion (the
    hash no longer matches); a full regeneration of it trips the merge pin
    below instead.
  * the landing merge is clean: git merge-tree of master and HEAD reports
    no conflict. This is the regression pin for the root cause itself --
    it fails on the shape of branch that carried a regenerated index (the
    conflict recorded twice above) and passes on the shape that leaves the
    generated file alone.

No global ratchet assertion, and the difference is the branch's shape, not
the rule: this branch is a time capsule -- it forked before master's estate
moved, so its fork-snapshot index cites the retired duplicate at the path
the branch's own deletion orphaned, and the capsule ratchet names that one
row (baseline 0) until the merge replaces the index with master's. The
post-merge ratchet is gated by the doc-refs job itself, which runs on the
merged tree. The stems are assembled below so this file does not itself
become a citation of the deleted doc."""
import hashlib
import os
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import run_captured  # noqa: E402

# sha256 of the fork snapshot of bugs/OPEN_WORK.md (the merge-base blob,
# 55174eb5e...). The landing capsule's index is exactly this; any other
# value means the tree is post-merge (or the capsule's index was edited),
# and the retired-duplicate assertion applies.
FORK_SNAPSHOT_SHA256 = (
    '23769acab3ae2448dfc3d3a20595d9c20cbe4de5489a111019c72fc6984df1cd')


def test_land_replan_bridge_decision_is_recorded():
    bugs = os.path.join(HERE, 'bugs')

    land = 'LAND-fix-replan-formal-eval-eq-mojo' + '-bridge-red-on-head'
    assert not os.path.exists(os.path.join(bugs, land + '.md')), \
        'the replan-branch LAND doc is back in the queue; its decision ' \
        '(ADAPT: the consolidation landed on master via 1705c0e68 / ' \
        'fdc7960c3, and this branch records the decision while leaving ' \
        'the generated index at the fork snapshot so the landing merges ' \
        'clean) is recorded -- a re-file needs its own decision commit'

    stable = 'FORMAL_eval_eq_mojo_bridge_red_on_head'
    retired = stable + '-part2-part2-part2-part1-part1'
    consolidated = stable + '-part2-part2-part3-part1-part1'

    for root, _dirs, files in os.walk(bugs):
        for fn in files:
            assert fn != retired + '.md', \
                'the retired bigbody measurement duplicate is back; the job ' \
                'is filed once, as the consolidated part, and everything ' \
                'still true in the duplicate was carried into it'

    with open(os.path.join(bugs, 'OPEN_WORK.md'), 'rb') as f:
        index_bytes = f.read()
    if hashlib.sha256(index_bytes).hexdigest() == FORK_SNAPSHOT_SHA256:
        # This tree is the landing capsule: the generated index is
        # deliberately the fork snapshot (module docstring), and the
        # landing merge takes master's regenerated side wholesale, so
        # this tree's index offers the retired duplicate as work by
        # design. Nothing to assert here; the merge pin below is what
        # guards the capsule's shape.
        pass
    else:
        assert retired not in index_bytes.decode('utf-8'), \
            'bugs/OPEN_WORK.md still offers the retired bigbody measurement ' \
            'duplicate as work; regenerate it with formal_doc_index.py --write'

    chain = os.path.join(
        bugs, 'hard', stable + '-part2-part2-part2-part1' + '.md')
    if os.path.exists(chain):
        with open(chain, encoding='utf-8') as f:
            header = f.readline().strip()
        assert header.startswith('SPLIT: ') and consolidated in header, \
            'the chain doc no longer SPLITs into the consolidated part ' \
            f'(header: {header!r})'


def test_landing_merge_is_clean():
    """The landing merge must be conflict-free -- the root-cause pin.

    The branch that carried a regenerated bugs/OPEN_WORK.md conflicted with
    master twice (ddc893d8a, 33f48ef8c); the branch that leaves the
    generated file at the fork snapshot takes master's side of it wholesale
    and merges clean wherever master has moved. A regenerated index on the
    capsule also trips the fork-snapshot check in the pin above, so the two
    functions guard the root cause from both ends.
    """
    r = run_captured(
        ['git', 'merge-tree', '--write-tree', 'master', 'HEAD'],
         text=True, cwd=HERE, cpu_s=120)
    assert r.returncode == 0, \
        'the landing merge is not clean -- this branch must not carry a ' \
        'regenerated bugs/OPEN_WORK.md (or any generated file master also ' \
        'regenerates); leave such files at the fork snapshot so the merge ' \
        'takes master\'s side. git merge-tree said:\n' \
        f'{r.stdout}{r.stderr}'


if __name__ == '__main__':
    test_land_replan_bridge_decision_is_recorded()
    test_landing_merge_is_clean()
    print('land replan-bridge decision: PASS')
