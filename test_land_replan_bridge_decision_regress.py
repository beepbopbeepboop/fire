#!/usr/bin/env python3
"""The LAND decision for the finished replan branch is recorded; its doc is gone.

The LAND doc for the finished replan branch (its stem is assembled in the
test below, never written out here, so this file does not become a citation
of the deleted doc) asked whether the finished branch of that name should
land. Its content is the bigbody_proof measurement replan:
one consolidated part doc, the duplicate retired, both SPLIT lines retargeted
at the consolidated part, the index regenerated. The decision was ADAPT, and
it is recorded twice: on the merge that brought the branch onto master
(85b128c05), and on master itself via the LAND task for the nested branch
(1705c0e68, integrated as fdc7960c3) which landed the same consolidation with
newer text. The branch that carried that merge then conflicted with master on
exactly three files (the consolidated doc, the generated index, one SPLIT
line) because master had landed the same consolidation; the convergence
commit 4ae5337be took master's versions of those three verbatim so the
landing merges clean, and the decision doc left the queue with this pin.

What this pin watches is the estate the decision left behind:

  * the decision doc stays gone -- a resurrection is noticed and needs its
    own decision commit, the way every other LAND decision doc here works;
  * the consolidation stands: the retired duplicate is nowhere under bugs/,
    the open-work index does not offer it as work, and the chain doc's SPLIT
    line names the consolidated part. The SPLIT assertion is guarded by
    existence: when the bigbody measurement itself lands, its record commit
    deletes the chain docs (the consolidated doc's Steps 5-6), and a pin
    that demanded them would be a false red against a legitimate deletion.

No global ratchet assertion, unlike the sibling decision pins in
test_doc_refs_ratchet_regress.py, and the difference is the branch's shape,
not the rule: those were written on trees whose estate was internally
consistent, and this branch is a time capsule -- it forked before master
moved the ceiling-registration doc to its class directory, so the index this
branch converged to (master's, which is what makes the merge clean) cites it
at the post-move path while the branch's own tree still carries the pre-move
one, and the ratchet names that one row until the merge applies master's
rename. The post-merge ratchet is gated by the doc-refs job itself, which
runs on the merged tree; what this pin adds over that job is the decision
doc's absence and the consolidation state, which no job pins for THIS
decision. The stems are assembled below so this file does not itself become
a citation of the deleted doc."""
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def test_land_replan_bridge_decision_is_recorded():
    bugs = os.path.join(HERE, 'bugs')

    land = 'LAND-fix-replan-formal-eval-eq-mojo' + '-bridge-red-on-head'
    assert not os.path.exists(os.path.join(bugs, land + '.md')), \
        'the replan-branch LAND doc is back in the queue; its decision ' \
        '(ADAPT: the consolidation landed on master via 1705c0e68 / ' \
        'fdc7960c3, this branch converged to master\'s versions of the ' \
        'three conflicting files and the doc left with the pin) is ' \
        'recorded -- a re-file needs its own decision commit'

    stable = 'FORMAL_eval_eq_mojo_bridge_red_on_head'
    retired = stable + '-part2-part2-part2-part1-part1'
    consolidated = stable + '-part2-part2-part3-part1-part1'

    for root, _dirs, files in os.walk(bugs):
        for fn in files:
            assert fn != retired + '.md', \
                'the retired bigbody measurement duplicate is back; the job ' \
                'is filed once, as the consolidated part, and everything ' \
                'still true in the duplicate was carried into it'

    with open(os.path.join(bugs, 'OPEN_WORK.md'), encoding='utf-8') as f:
        index = f.read()
    assert retired not in index, \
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


if __name__ == '__main__':
    test_land_replan_bridge_decision_is_recorded()
    print('land replan-bridge decision: PASS')
