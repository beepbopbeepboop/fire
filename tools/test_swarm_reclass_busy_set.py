#!/usr/bin/env python3
"""The reclass pass must survive a running worker, and the swarm must reload its own code.

Regression for SWARM_reclass_busy_set_crash: `apply_moves` used to build its busy set from
task *dicts* (`{t for t in C.load().values() ...}`), which raised `TypeError: cannot use 'dict' as a
set element` on every pass (157 times in swarm.out) whenever any worker was running. And because the
swarm is a long-lived process, a fix landed after it started (e2aca65eb) kept failing in memory until
a human restarted it.

Run: python3 tools/test_swarm_reclass_busy_set.py
"""
import argparse, json, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import control as C
import dangling_doc_refs as D
import swarm as S


def running_task(name, claims):
    return {"state": "running", "pid": os.getpid(), "worktree": "/nonexistent", "branch": "work/" + name,
            "claims": claims, "model": "m", "pool": "mid-free", "started": "2026-11-10 00:00:00"}


class ReclassBusySet(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.main = os.path.join(self.tmp, "main")
        self.ctl = os.path.join(self.tmp, "ctl")
        os.makedirs(os.path.join(self.main, "bugs"))
        os.makedirs(self.ctl)
        # apply_moves finds a doc's path through bug_docs, which only reports docs MASTER has
        # (swarm.master_docs): the fixture tree must be a real repo on master, or every doc
        # correctly looks "gone or fixed" and nothing moves.
        self.g("init", "-q", "-b", "master")
        self.g("config", "user.email", "t@t")
        self.g("config", "user.name", "t")
        self.saved_hash, self.saved_fd = S._CODE_HASH, S._LOCK_FD

    def tearDown(self):
        S._CODE_HASH, S._LOCK_FD = self.saved_hash, self.saved_fd
        shutil.rmtree(self.tmp, ignore_errors=True)

    def g(self, *a):
        return subprocess.run(["git", *a], cwd=self.main, capture_output=True, text=True)

    def write_doc(self, rel, body="# doc\n"):
        path = os.path.join(self.main, "bugs", rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").write(body)
        # committed where it is meant to be seen (see setUp): a fixture doc that is only on
        # disk is not a doc the reclass pass may move.
        self.g("add", "--", os.path.relpath(path, self.main))
        self.g("commit", "-qm", "doc: " + rel)
        return path

    def fake_git(self, main):
        """Just enough git for apply_moves: `mv` really moves, everything else succeeds."""
        def _git(*a):
            if a[:2] == ("mv",) or a[0] == "mv":
                os.rename(os.path.join(main, a[1]), os.path.join(main, a[2]))
            return 0, ""
        return _git

    def run_apply_moves(self, tasks, pending):
        st = {"pending": dict(pending)}
        with mock.patch.object(C, "load", return_value=tasks), \
             mock.patch.object(C, "MAIN", self.main), \
             mock.patch.object(C, "ctl_dir", return_value=self.ctl), \
             mock.patch.object(S, "state_path", return_value=os.path.join(self.ctl, "swarm.json")), \
             mock.patch.object(S, "_move_citations", return_value=[]), \
             mock.patch.object(S, "_git", side_effect=self.fake_git(self.main)):
            S.apply_moves(st)
        return json.load(open(os.path.join(self.ctl, "swarm.json")))

    def test_apply_moves_moves_a_doc_while_another_task_is_running(self):
        """The crash: a running worker made the busy set hold dicts. The doc must move anyway."""
        self.write_doc("" + "SUITE_x" + ".md")
        state = self.run_apply_moves({"bug-live": running_task("bug-live", ["bug:OTHER"])},
                                     {"SUITE_x": "mid"})
        self.assertTrue(os.path.exists(os.path.join(self.main, "bugs", "mid", "" + "SUITE_x" + ".md")),
                        "the escalated doc must reach its new class")
        self.assertNotIn("SUITE_x", state.get("pending", {}),
                         "a moved doc is no longer pending: the next pass must not move it again")

    def test_apply_moves_leaves_a_doc_a_running_task_holds(self):
        """The busy check still works: a doc a live worker holds is not moved out from under it."""
        self.write_doc("" + "SUITE_y" + ".md")
        tasks = {"bug-live": running_task("bug-live", ["bug:SUITE_y"])}
        self.run_apply_moves(tasks, {"SUITE_y": "mid"})
        self.assertTrue(os.path.exists(os.path.join(self.main, "bugs", "" + "SUITE_y" + ".md")),
                        "a held doc stays where it is")
        self.assertFalse(os.path.exists(os.path.join(self.main, "bugs", "mid", "" + "SUITE_y" + ".md")))

    def test_no_running_task_still_moves(self):
        self.write_doc("" + "SUITE_z" + ".md")
        self.run_apply_moves({}, {"SUITE_z": "hard"})
        self.assertTrue(os.path.exists(os.path.join(self.main, "bugs", "hard", "" + "SUITE_z" + ".md")))

    def test_move_into_hard_indexes_the_doc(self):
        """Regression for gate-doc-refs-stale-verdicts (f26e815e52): a reclass move into bugs/hard/ committed only
        the doc, so it arrived with no row in the hand-maintained index `HardIndexIsTrue` checks and the
        doc-refs-stale-verdicts job went red on master. The same breakage was hand-fixed four times by adding the
        missing rows; the move itself must now keep the index in step."""
        # Fixture doc names are joined at runtime, as elsewhere in this file: this file is scanned by the
        # dangling-citation walk, so a literal fixture name would be counted as a citation of a deleted doc.
        def row(stem):
            return "| `" + stem + ".md` | see doc | workers |\n"
        self.write_doc("hard/README.md",
                       "# hard\n\n| doc | what it needs | for |\n|---|---|---|\n" + row("SUITE_other"))
        self.write_doc("" + "SUITE_w" + ".md")
        self.run_apply_moves({}, {"SUITE_w": "hard"})
        self.assertTrue(os.path.exists(os.path.join(self.main, "bugs", "hard", "" + "SUITE_w" + ".md")))
        readme = open(os.path.join(self.main, "bugs", "hard", "README.md")).read()
        self.assertIn(row("SUITE_w").rstrip("\n"), readme,
                      "a doc moved into bugs/hard/ must gain its index row in the same commit")
        self.assertIn(row("SUITE_other").rstrip("\n"), readme,
                      "the existing rows must survive the sync")

    def test_move_out_of_hard_drops_its_index_row(self):
        """The other direction: a row left behind for a doc that left bugs/hard/ names a file the index check
        cannot find under bugs/hard/, so it fails the same job from the other side."""
        def row(stem):   # joined, not literal: see above
            return "| `" + stem + ".md` | see doc | workers |\n"
        self.write_doc("hard/README.md",
                       "# hard\n\n| doc | what it needs | for |\n|---|---|---|\n"
                       + row("SUITE_v") + row("SUITE_other"))
        self.write_doc("hard/" + "SUITE_v" + ".md")
        self.run_apply_moves({}, {"SUITE_v": "mid"})
        self.assertTrue(os.path.exists(os.path.join(self.main, "bugs", "mid", "" + "SUITE_v" + ".md")))
        readme = open(os.path.join(self.main, "bugs", "hard", "README.md")).read()
        self.assertNotIn("`" + "SUITE_v" + ".md`", readme,
                         "a doc that left bugs/hard/ must lose its index row in the same commit")
        self.assertIn(row("SUITE_other").rstrip("\n"), readme)


class UnparkDoc(unittest.TestCase):
    """Step 1 of the xhard-unpark filing: the sanctioned resume.

    A hand `git mv` out of the parked directory rewrote no citer and added
    no hard-index row (steps 2 and 3 landed separately: the index rows via
    `_sync_hard_index`, the stale-parked guard in `dangling_doc_refs`).
    `unpark_doc` is the one operation that was missing: move, rewrite every
    LIVE citer (`stale_parked_citations` classification against the simulated
    post-move tree), sync the hard index, one commit. The planted corpus
    pins the classification, or the rewrite proves nothing: a frozen parked
    record and a still-parked citation and a gone-doc citation must survive
    untouched beside the live rewrites.

    Planted paths are joined at runtime, as elsewhere in this file: this
    file is scanned by the dangling walk, so a literal parked path here
    would itself be counted as a citation of a doc that is not there.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.main = os.path.join(self.tmp, "main")
        self.ctl = os.path.join(self.tmp, "ctl")
        os.makedirs(os.path.join(self.main, "bugs"))
        os.makedirs(self.ctl)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _at(self, directory, stem):
        return 'bugs/' + directory + '/' + stem + '.md'

    def write(self, rel, body="# doc\n"):
        path = os.path.join(self.main, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").write(body)
        return path

    def row(self, stem):   # joined, not literal: see ReclassBusySet
        return "| `" + stem + ".md` | see doc | workers |\n"

    def run_unpark(self, spec, to, citers=(), tasks=None):
        calls = []

        def fake_git(*a):
            calls.append(a)
            if a[0] == "mv":
                os.rename(os.path.join(self.main, a[1]),
                          os.path.join(self.main, a[2]))
            return 0, ""

        with mock.patch.object(C, "load", return_value=tasks or {}), \
             mock.patch.object(C, "MAIN", self.main), \
             mock.patch.object(C, "ctl_dir", return_value=self.ctl), \
             mock.patch.object(S, "_move_citations", return_value=list(citers)), \
             mock.patch.object(S, "_git", side_effect=fake_git):
            result = S.unpark_doc(spec, to)
        return result, calls

    def test_unpark_to_hard_moves_rewrites_live_citers_and_indexes(self):
        resumed, parked, gone = ('SUITE_unpark_resumed', 'SUITE_unpark_parked',
                                 'SUITE_unpark_gone')
        old = self._at('xhard', resumed)
        new = self._at('hard', resumed)
        self.write(old, '# resumed doc\n')
        self.write(self._at('xhard', parked), '# still parked\n')
        self.write('bugs/hard/README.md',
                   '# hard\n\n| doc | what it needs | for |\n|---|---|---|\n'
                   + self.row('SUITE_other'))
        live_py = 'live.py'
        live_mojo = 'live.mojo'
        gone_citer = 'gone_citer.py'
        frozen = self._at('xhard', 'frozen_citer')
        self.write(live_py, 'see %s and %s again\n' % (old, old))
        self.write(live_mojo, 'see %s\nsee %s\n' % (old, self._at('xhard', parked)))
        self.write(gone_citer, 'see %s\nsee %s\n' % (old, self._at('xhard', gone)))
        self.write(frozen, 'see %s\n' % old)
        # The full parked path is accepted as the spec, as a hand resume names it.
        (_old, _new, rewritten), calls = self.run_unpark(
            old, 'hard',
            citers=[live_py, live_mojo, gone_citer, frozen])
        self.assertEqual((_old, _new), (old, new))
        self.assertFalse(os.path.exists(os.path.join(self.main, old)))
        self.assertTrue(os.path.exists(os.path.join(self.main, new)))
        self.assertEqual(open(os.path.join(self.main, live_py)).read(),
                         'see %s and %s again\n' % (new, new),
                         'every live citation of the parked path must be '
                         'rewritten to the class directory')
        mojo = open(os.path.join(self.main, live_mojo)).read()
        self.assertIn(new, mojo, 'a .mojo citer is a live citer too')
        self.assertIn(self._at('xhard', parked), mojo,
                      'a citation of a STILL-parked doc must not be touched')
        gone_text = open(os.path.join(self.main, gone_citer)).read()
        self.assertIn(new, gone_text)
        self.assertIn(self._at('xhard', gone), gone_text,
                      "a gone-doc citation is the ratchet's case, not this rewrite's")
        self.assertEqual(open(os.path.join(self.main, frozen)).read(),
                         'see %s\n' % old,
                         'a frozen parked record must not be rewritten')
        readme = open(os.path.join(self.main, 'bugs/hard/README.md')).read()
        self.assertIn(self.row(resumed).rstrip('\n'), readme,
                      'a doc unparked into bugs/hard/ must gain its index row')
        self.assertIn(self.row('SUITE_other').rstrip('\n'), readme)
        self.assertEqual(rewritten,
                         sorted([live_py, live_mojo, gone_citer,
                                 'bugs/hard/README.md']))
        commits = [a for a in calls if a[0] == 'commit']
        self.assertEqual(len(commits), 1, 'the unpark must be one commit')
        committed = commits[0][commits[0].index('--') + 1:]
        for p in (old, new, live_py, live_mojo, gone_citer,
                  'bugs/hard/README.md'):
            self.assertIn(p, committed,
                          'the one commit must name every touched path')
        self.assertNotIn(frozen, committed)
        rows = D.stale_parked_citations(root=self.main,
                                         citers=[live_py, live_mojo, gone_citer])
        self.assertEqual(rows, [],
                         'after the unpark no live citer may be stale')

    def test_unpark_to_mid_moves_without_an_index_row(self):
        resumed = 'SUITE_unpark_mid'
        old, new = self._at('xhard', resumed), self._at('mid', resumed)
        self.write(old)
        index = '# hard\n\n| doc | what it needs | for |\n|---|---|---|\n' \
            + self.row('SUITE_other')
        self.write('bugs/hard/README.md', index)
        self.write('live.py', 'see %s\n' % old)
        (_o, _n, rewritten), calls = self.run_unpark(
            resumed, 'mid', citers=['live.py'])
        self.assertEqual(_n, new)
        self.assertTrue(os.path.exists(os.path.join(self.main, new)))
        self.assertEqual(open(os.path.join(self.main, 'live.py')).read(),
                         'see %s\n' % new)
        self.assertEqual(open(os.path.join(self.main,
                                           'bugs/hard/README.md')).read(), index,
                         'a doc that did not cross into bugs/hard/ changes no row')
        commits = [a for a in calls if a[0] == 'commit']
        self.assertNotIn('bugs/hard/README.md',
                         commits[0][commits[0].index('--') + 1:])

    def test_unpark_rewrites_the_moved_docs_own_self_citation(self):
        """The guard prunes parked citers, so the moved doc's own citation of
        its parked path is invisible to the simulation; the rewrite must
        still catch it or the resumed doc flags itself stale."""
        resumed = 'SUITE_unpark_self'
        old, new = self._at('xhard', resumed), self._at('hard', resumed)
        self.write(old, '# doc\nsee %s\n' % old)
        self.run_unpark(resumed, 'hard', citers=[])
        self.assertEqual(open(os.path.join(self.main, new)).read(),
                         '# doc\nsee %s\n' % new)

    def test_unpark_refuses_what_it_must_not_move_over_or_from(self):
        resumed = 'SUITE_unpark_refused'
        old, new = self._at('xhard', resumed), self._at('hard', resumed)
        # Not parked at all.
        with self.assertRaises(ValueError):
            self.run_unpark(resumed, 'hard')
        # Destination already exists: never move over a live doc.
        self.write(old, '# parked\n')
        self.write(new, '# live\n')
        with self.assertRaises(ValueError):
            self.run_unpark(resumed, 'hard')
        self.assertEqual(open(os.path.join(self.main, old)).read(), '# parked\n')
        self.assertEqual(open(os.path.join(self.main, new)).read(), '# live\n')
        # Unknown class (the CLI choices refuse it first; the function too).
        with self.assertRaises(ValueError):
            self.run_unpark(resumed, 'xhard')

    def test_unpark_leaves_a_doc_a_running_task_holds(self):
        resumed = 'SUITE_unpark_held'
        self.write(self._at('xhard', resumed))
        tasks = {'bug-live': running_task('bug-live', ['bug:' + resumed])}
        with self.assertRaises(ValueError):
            self.run_unpark(resumed, 'hard', tasks=tasks)
        self.assertTrue(os.path.exists(
            os.path.join(self.main, self._at('xhard', resumed))),
            'a held doc must not move out from under its worker')


class ControlUnparkDelegation(unittest.TestCase):
    """`control.py unpark` delegates to swarm (which owns moves) by subprocess.

    The reverse import would load control twice when control runs as
    `__main__`, so the command is an argv plus a propagated exit code; pin
    both, or the sanctioned front door silently becomes a second,
    drifting implementation of the move.
    """

    def _cmd(self, returncode, stdout='', stderr=''):
        done = subprocess.CompletedProcess([], returncode, stdout, stderr)
        with mock.patch.object(C.subprocess, 'run', return_value=done) as run:
            a = argparse.Namespace(stem='SUITE_unpark_x', to='hard')
            try:
                C.cmd_unpark(a)
                rc = 0
            except SystemExit as e:
                rc = e.code
        return rc, run

    def test_delegates_to_swarm_unpark_in_this_tree(self):
        rc, run = self._cmd(0, stdout='unparked x\n')
        self.assertEqual(rc, 0)
        argv = run.call_args[0][0]
        self.assertEqual(argv, [sys.executable,
                                os.path.join(C.MAIN, 'tools', 'swarm.py'),
                                '--unpark', 'SUITE_unpark_x', '--to', 'hard'])
        self.assertEqual(run.call_args[1].get('cwd'), C.MAIN)

    def test_a_swarm_refusal_propagates_as_the_exit_code(self):
        rc, _run = self._cmd(3, stderr='unpark: no parked doc\n')
        self.assertEqual(rc, 3)


class ReloadOwnCode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.saved_hash, self.saved_fd, self.saved_here = S._CODE_HASH, S._LOCK_FD, S.HERE

    def tearDown(self):
        S._CODE_HASH, S._LOCK_FD, S.HERE = self.saved_hash, self.saved_fd, self.saved_here
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_code_hash_follows_contents_not_mtime(self):
        tool = os.path.join(self.tmp, "swarm.py")
        open(tool, "w").write("a = 1\n")
        with mock.patch.object(S, "HERE", self.tmp):
            h1 = S.code_hash()
            os.utime(tool, (0, 0))                      # touch only
            self.assertEqual(S.code_hash(), h1, "a touched file is not a code change")
            open(tool, "w").write("a = 2\n")
            self.assertNotEqual(S.code_hash(), h1, "an edited file is a code change")

    def test_stale_code_re_execs_with_the_same_pid_and_script(self):
        fd = os.open(os.path.join(self.tmp, "lock"), os.O_RDWR | os.O_CREAT)
        S._CODE_HASH, S._LOCK_FD = "deadbeef", fd
        calls = []
        with mock.patch.object(S.os, "execv", side_effect=lambda *a: calls.append(a)):
            self.assertFalse(S.stale_code())
        self.assertEqual(len(calls), 1, "a changed tools/*.py must re-exec the swarm")
        self.assertEqual(calls[0][0], sys.executable)
        self.assertEqual(calls[0][1], [sys.executable, S.SCRIPT] + sys.argv[1:])
        self.assertIsNone(S._LOCK_FD, "the lock fd must be closed, or the new image sees its own lock")

    def test_stale_code_is_a_noop_when_the_code_is_unchanged(self):
        with mock.patch.object(S, "HERE", self.tmp):
            S._CODE_HASH = S.code_hash()
        S._LOCK_FD = None
        with mock.patch.object(S.os, "execv", side_effect=AssertionError("must not re-exec")):
            self.assertFalse(S.stale_code())


if __name__ == "__main__":
    unittest.main()
