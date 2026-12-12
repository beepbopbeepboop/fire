#!/usr/bin/env python3
"""A DROP decision on a LAND doc is terminal for that branch tip (the orchestration bug where a dropped LAND doc was re-filed).

The land worker decides DROP by deleting bugs/LAND-<root>.md with a commit saying so. Before this fix nothing
read that decision: the rescue survey (swarm.survey_dead_work) re-queued the same dead attempt at the same tip
because its doc was absent, and integrate.pick_candidates re-filed the LAND doc, so a dropped branch looped.

Pinned here:
  1. control.dropped_branches() reads the DROP from master's history: {branch: the tip that was assessed}.
     The tip is refs/archive/<branch>, which land_doc sets whenever it files the doc.
  2. The rescue survey does not re-queue a dropped branch at that tip.
  3. pick_candidates does not re-file the LAND doc for it.
  4. A branch that has moved past the dropped tip is a new question: the survey queues it again.

Uses temp git repos and a temp registry, so the live registry and bugs/ are never touched.

Run: python3 tools/test_orch_drop_decision.py
"""
import json, os, sys, tempfile, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import control as C
import integrate as I
import swarm as S
import test_swarm_rescue as R

BRANCH = "work/bug-orch-x"
CLAIM = "bug:ORCH_x"
NAME = "bug-orch-x"
LAND_DOC = R.docpath("LAND-orch-x")   # built at runtime, as test_swarm_rescue does: a literal reads as a citation


def land_doc_text(branch):
    """The shape integrate.land_doc writes: the branch is named on the `**Branch:**` line."""
    return ("# Land: should finished branch %s land?\n\n**Branch:** `%s` (task `%s`; its tip is also saved as "
            "`refs/archive/%s`, so dropping it loses nothing).\n**Age:** 1 day\n" % (branch, branch, NAME, branch))


def file_land_doc(env, branch, tip):
    """What land_doc does on filing: the LAND doc is committed on master, and the tip is archived."""
    env.doc(LAND_DOC, land_doc_text(branch))
    env.g("update-ref", C.ARCHIVE_REF + branch, tip)


def drop_land_doc(env):
    """The land worker's DROP: delete the doc on master, with a commit whose subject says DROP."""
    env.g("rm", "-q", LAND_DOC)
    env.g("commit", "-qm", "drop LAND-orch-x: obsolete; master has its only change")


def make_task(env, name, branch, claims):
    """A dead worker's registry entry, as C.load() returns it (the survey reads the registry; pick_candidates
    reads it through C.load, which is patched to this dict so the test needs no slot bookkeeping)."""
    wt = os.path.join(env.repo, "..", "wt-" + name)
    os.makedirs(wt, exist_ok=True)
    open(os.path.join(wt, "exitcode"), "w").write("0\n")
    return {"state": "running", "pid": 999999, "branch": branch, "worktree": wt, "claims": claims,
            "cls": "easy", "started": "2026-12-01", "model": "m", "slot": 0}


def pick(env, task):
    """pick_candidates over one dead task, with its master-side reads pointed at the temp repo."""
    stuck = []
    with mock.patch.object(C, "MAIN", env.repo), mock.patch.object(C, "load", return_value={NAME: task}), \
         mock.patch.object(C, "doc_exists_for", return_value=False), \
         mock.patch.object(C, "verdict", return_value=""):
        cands = I.pick_candidates(quiet=True, stuck_out=stuck)
    return cands, [s[0] for s in stuck]


class DropDecision(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.env = R.Env(os.path.join(self._tmp.name, "a"))
        self.head = self.env.branch(BRANCH, paths=("tests/test_x.py", "src/x.py"))
        self.task = make_task(self.env, NAME, BRANCH, [CLAIM])

    def tearDown(self):
        self._tmp.cleanup()

    def test_land_doc_filed_then_dropped_is_read_as_a_drop(self):
        file_land_doc(self.env, BRANCH, self.head)
        self.assertEqual(C.dropped_branches(main=self.env.repo), {}, "a live LAND doc is not a drop")
        drop_land_doc(self.env)
        self.assertEqual(C.dropped_branches(main=self.env.repo), {BRANCH: self.head})

    def test_survey_does_not_requeue_a_dropped_tip(self):
        file_land_doc(self.env, BRANCH, self.head)
        env_ctl = self.env.ctl
        self.env.task(NAME, BRANCH, [CLAIM])
        self.assertEqual(R.run_survey(self.env, {}), 1, "control: an undropped dead attempt is rescued")
        drop_land_doc(self.env)
        for f in self.env.queue():                     # clear the control's queue item: the next pass starts clean
            os.remove(os.path.join(env_ctl, "queue", f))
        self.assertEqual(R.run_survey(self.env, {}), 0, "a DROP at the current tip must not re-queue the rescue")
        self.assertEqual(self.env.queue(), [])

    def test_pick_candidates_does_not_refile_a_dropped_tip(self):
        file_land_doc(self.env, BRANCH, self.head)
        _, stuck = pick(self.env, self.task)
        self.assertEqual(stuck, [NAME], "control: an undropped unlanded branch is filed as a LAND doc")
        drop_land_doc(self.env)
        cands, stuck = pick(self.env, self.task)
        self.assertEqual(stuck, [], "a DROP at the current tip must not re-file the LAND doc")
        self.assertEqual(cands, [])

    def test_a_moved_branch_is_a_new_question(self):
        file_land_doc(self.env, BRANCH, self.head)
        drop_land_doc(self.env)
        self.env.advance(BRANCH)                       # the branch gets a commit after the DROP
        self.env.task(NAME, BRANCH, [CLAIM])
        self.assertEqual(R.run_survey(self.env, {}), 1, "new commits after a DROP re-arm the rescue")
        _, stuck = pick(self.env, self.task)
        self.assertEqual(stuck, [NAME], "new commits after a DROP re-arm the LAND doc")


if __name__ == "__main__":
    unittest.main()
