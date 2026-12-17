#!/usr/bin/env python3
"""The phantom LAND doc: a failed filing leaves nothing behind, and the feed queues only docs master has.

    python3 tools/test_orch_phantom_land_doc.py

The 2026-12-17 ORCH phantom-LAND-doc bug: integrate.commit_doc staged a LAND doc, and its
`git commit --only` was then refused — "fatal: cannot do a partial commit during a merge." — because
the controller's main checkout was mid-merge with a conflict. The doc stayed STAGED in the main
checkout, and swarm.feed globs the working tree: it queued the doc as a real bug, twice (two
workers, each cut from master, each finding no doc to fix and nothing to `git rm`). The same staged
file wedged later passes ("could not stash the working tree edits", "the main checkout has staged
changes").

Pinned here:
 1. commit_doc during a merge (MERGE_HEAD present) fails WITHOUT leaving the doc staged or on
    disk: a doc that was not tracked before the call is removed, a tracked doc keeps its
    (unstaged) edits, and the merge state itself is untouched.
 2. land_doc's whole filing during a merge: it raises, leaves nothing behind, and the branch tip
    is archived first — the work survives the failed filing.
 3. A merge that clears WHILE the bounded retry waits lets the commit go through.
 4. feed() queues only docs master has: an untracked and a staged phantom are never queued;
    bug_docs() and feed_docs() agree ("the doc IS on master" means on master).
 5. replan_unserved() does not queue a replan for a doc that exists only in the working tree.

Uses temporary git trees and a temporary control registry, so the live registry and bugs/ are
never read or written."""
import os, subprocess, sys, tempfile
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import control as C
import integrate as I
import swarm as S


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    return cond


def docpath(stem):
    """A bugs/ path built, never written as a literal: this file's fixture doc names are synthetic,
    and a literal `NAME.md` in source reads as a dangling citation to the estate ratchet (the
    test_swarm_rescue.py rule)."""
    return "bugs/" + stem + ".md"


def hardpath(stem):
    """The bugs/hard/ spelling of the same rule."""
    return "bugs/hard/" + stem + ".md"


def git(repo, *a):
    return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True)


class Repo:
    """A temp git tree on master with a bugs/ dir — and, optionally, a branch carrying a commit and
    a conflicted merge in progress: the exact state the controller's main checkout was in on
    2026-12-17 (MERGE_HEAD present, one UU file)."""

    def __init__(self, tmp, merge=False, branch=None):
        self.repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(self.repo, "bugs"))
        git(self.repo, "init", "-q", "-b", "master")
        git(self.repo, "config", "user.email", "t@t")
        git(self.repo, "config", "user.name", "t")
        self._commit("other.txt", "base\n", "init")
        self._commit(docpath("SEED"), "# a doc master has\n", "seed doc")
        if branch:
            git(self.repo, "checkout", "-q", "-b", branch)
            self._commit("work.txt", "branch work\n", "branch commit")
            git(self.repo, "checkout", "-q", "master")
        if merge:
            git(self.repo, "checkout", "-q", "-b", "side")
            self._commit("other.txt", "side\n", "side")
            git(self.repo, "checkout", "-q", "master")
            self._commit("other.txt", "master\n", "master change")
            git(self.repo, "merge", "side")            # conflicts: other.txt UU, MERGE_HEAD present
            assert self.merging(), "the fixture must be mid-merge"

    def _commit(self, path, content, msg):
        p = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(content)
        git(self.repo, "add", "--", path)
        git(self.repo, "commit", "-qm", msg)

    def write(self, rel, body):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(body)
        return p

    def merging(self):
        return git(self.repo, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0

    def status(self, path):
        # RAW stdout, not stripped: the porcelain status's leading space IS the verdict
        # (" M" = modified-unstaged, "M " = staged), and strip() eats it.
        return git(self.repo, "status", "--porcelain", "--", path).stdout

    def staged(self):
        return git(self.repo, "diff", "--cached", "--name-only").stdout.split()

    def on_master(self, path):
        return git(self.repo, "cat-file", "-e", "master:" + path).returncode == 0


def test_failed_filing_of_a_new_doc_leaves_nothing(tmp):
    """A brand-new (untracked-before) doc: after the failed filing the doc is GONE — not staged,
    not untracked — and the merge state is untouched."""
    env = Repo(os.path.join(tmp, "a"), merge=True)
    saved = C.MAIN
    C.MAIN = env.repo
    try:
        p = env.write(docpath("LAND-GONE"), "# Land: phantom\n")
        with mock.patch.object(I.time, "sleep", lambda s: None):
            try:
                I.commit_doc(p, "land: x cannot land (test); the doc is the work")
                raised = False
            except RuntimeError:
                raised = True
        ok = check("commit_doc raises while the merge never clears", raised)
        ok &= check("the doc is not left staged", docpath("LAND-GONE") not in env.staged())
        ok &= check("the doc is not left on disk (untracked is the same phantom)", not os.path.exists(p))
        ok &= check("the working tree has no entry for it", env.status(docpath("LAND-GONE")) == "")
        ok &= check("the merge itself is untouched", env.merging() and "UU" in env.status("other.txt"))
    finally:
        C.MAIN = saved
    return ok


def test_failed_filing_of_a_tracked_doc_keeps_its_edits_unstaged(tmp):
    """A doc master already has (land_doc appending a Status entry to it): the failed filing
    unstages the append but does NOT delete the file — the doc is real on master, and the edit
    belongs to whatever appended it."""
    env = Repo(os.path.join(tmp, "b"), merge=True)
    saved = C.MAIN
    C.MAIN = env.repo
    try:
        rel = docpath("SEED")                          # SEED is committed on master
        p = os.path.join(env.repo, rel)
        with open(p, "a") as f:
            f.write("\n## Status\n- appended by a filing that could not commit\n")
        with mock.patch.object(I.time, "sleep", lambda s: None):
            try:
                I.commit_doc(p, "land: append a Status entry")
                raised = False
            except RuntimeError:
                raised = True
        ok = check("the append fails while the merge is in progress", raised)
        ok &= check("the doc is still on disk", os.path.exists(p))
        ok &= check("the append is not left staged", rel not in env.staged())
        ok &= check("the append is still in the working tree", "Status" in open(p).read())
        ok &= check("the doc shows modified-unstaged, not staged", env.status(rel) == " M " + rel + "\n")
    finally:
        C.MAIN = saved
    return ok


def test_land_doc_filing_during_a_merge_leaves_nothing_and_keeps_the_tip(tmp):
    """land_doc's whole filing during a merge: the branch tip is archived FIRST (the work
    survives), then the doc write + commit fail — and nothing is left behind for the feed."""
    env = Repo(os.path.join(tmp, "c"), merge=True, branch="work/bug-phantom")
    saved = C.MAIN
    C.MAIN = env.repo
    t = {"branch": "work/bug-phantom", "summary": "fix the phantom", "claims": ["bug:PHANTOM"]}
    try:
        with mock.patch.object(I.time, "sleep", lambda s: None):
            try:
                I.land_doc("fix-merge-phantom", t, "conflicts with master", "Branch: work/bug-phantom")
                raised = False
            except RuntimeError:
                raised = True
        ok = check("land_doc's filing raises while the merge is in progress", raised)
        left = [f for f in os.listdir(os.path.join(env.repo, "bugs")) if "LAND" in f]
        ok &= check("no LAND doc is left on disk", left == [])
        ok &= check("no LAND doc is left staged", not any("LAND" in s for s in env.staged()))
        tip = git(env.repo, "rev-parse", "--verify", "-q", C.ARCHIVE_REF + "work/bug-phantom").stdout.strip()
        head = git(env.repo, "rev-parse", "--verify", "work/bug-phantom").stdout.strip()
        ok &= check("the branch tip is archived anyway: the work survives the failed filing",
                    tip != "" and tip == head)
    finally:
        C.MAIN = saved
    return ok


def test_a_merge_that_clears_during_the_wait_lets_the_commit_through(tmp):
    """The bounded wait is not just a slower failure: a merge that finishes while commit_doc
    retries clears MERGE_HEAD, and the doc reaches master. (The full `git commit` that concludes
    the merge takes the whole index — including the doc commit_doc staged — so the retry's
    "nothing to commit" IS the success path; the filing landed either way.)"""
    env = Repo(os.path.join(tmp, "e"), merge=True)
    saved = C.MAIN
    C.MAIN = env.repo
    try:
        p = env.write(docpath("LAND-LATE"), "# Land: late\n")

        def resolve_then_sleep(_s):
            open(os.path.join(env.repo, "other.txt"), "w").write("resolved\n")
            git(env.repo, "add", "--", "other.txt")
            git(env.repo, "commit", "-qm", "merge resolved")

        with mock.patch.object(I.time, "sleep", resolve_then_sleep):
            try:
                I.commit_doc(p, "land: x cannot land (test)")
                raised = False
            except RuntimeError:
                raised = True
        ok = check("the commit goes through once the merge clears", not raised)
        ok &= check("the doc is on master", env.on_master(docpath("LAND-LATE")))
        ok &= check("MERGE_HEAD is gone", not env.merging())
    finally:
        C.MAIN = saved
    return ok


def test_feed_queues_only_docs_master_has(tmp):
    """The phantom's second half: MAIN's working tree holds an UNTRACKED doc and a STAGED doc
    that master does not have. The feed must queue only the doc master has — a worker cut from
    master cannot see the others."""
    env = Repo(os.path.join(tmp, "f"))            # master has the SEED doc; no merge
    env.write(docpath("LAND-UNTRACKED"), "# phantom\n")
    env.write(docpath("LAND-STAGED"), "# phantom\n")
    git(env.repo, "add", "--", docpath("LAND-STAGED"))
    ctl = os.path.join(tmp, "ctl")
    os.makedirs(ctl)
    queued = []
    saved = (C.MAIN, S.log, S.BUSY, os.environ.get("CONTROL_CTL_DIR"))
    C.MAIN = env.repo
    S.log = lambda *a, **k: None
    S.BUSY = {"names": set(), "claims": set()}
    os.environ["CONTROL_CTL_DIR"] = ctl
    try:
        with mock.patch.object(C, "load_pool", return_value={
                 "slots": [{"name": "s1", "model": "m1", "count": 3, "class": "easy"}],
                 "skip": [], "feed": ["bugs/*.md"]}), \
             mock.patch.object(C, "load", return_value={}), \
             mock.patch.object(C, "running_by_slot", return_value={}), \
             mock.patch.object(S, "enqueue_doc",
                               side_effect=lambda doc, base, cls, name: queued.append(doc) or True):
            made = S.feed()
        ok = check("the feed queues the doc master has, and only it", made == 1 and queued == ["SEED"])
        ok &= check("the untracked phantom is not queued", "LAND-UNTRACKED" not in queued)
        ok &= check("the staged phantom is not queued", "LAND-STAGED" not in queued)
        ok &= check("bug_docs agrees: only the master doc is real",
                    S.bug_docs("SEED") == ["SEED"] and S.bug_docs("LAND-STAGED") == []
                    and S.bug_docs("LAND-UNTRACKED") == [])
        docs = [os.path.relpath(d, env.repo) for d in S.feed_docs({"feed": ["bugs/*.md"]})]
        ok &= check("feed_docs intersects the glob with master's bugs/ tree", docs == [docpath("SEED")])
    finally:
        C.MAIN, S.log, S.BUSY, prev = saved
        if prev is None:
            os.environ.pop("CONTROL_CTL_DIR", None)
        else:
            os.environ["CONTROL_CTL_DIR"] = prev
    return ok


def test_replan_skips_docs_master_does_not_have(tmp):
    """replan_unserved's glob reads the working tree too: a phantom doc at an unserved class must
    not queue a replan worker that starts from master and cannot see the doc."""
    env = Repo(os.path.join(tmp, "g"))
    os.makedirs(os.path.join(env.repo, "bugs", "hard"))
    env.write(hardpath("HARDPHANTOM"), "# phantom at hard\n")     # untracked: master has no such doc
    env.write(hardpath("HARDREAL"), "# real at hard\n")
    git(env.repo, "add", "--", hardpath("HARDREAL"))
    git(env.repo, "commit", "-qm", "a real hard doc")
    q = os.path.join(tmp, "queue")
    os.makedirs(q)
    cmds = []
    real_run = subprocess.run

    def smart_run(cmd, *a, **k):
        # master_docs's `git ls-tree` must reach the real fixture repo; only the control.py
        # enqueue is faked.
        if any("enqueue" in str(part) for part in cmd):
            cmds.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, *a, **k)

    saved = (C.MAIN, S.log)
    C.MAIN = env.repo
    S.log = lambda *a, **k: None
    try:
        with mock.patch.object(S, "unserved_classes", return_value={"hard": ["opus"]}), \
             mock.patch.object(C, "load_pool", return_value={"slots": [], "skip": []}), \
             mock.patch.object(C, "load", return_value={}), \
             mock.patch.object(C, "qdir", return_value=q), \
             mock.patch.object(S, "claim_held", return_value=False), \
             mock.patch.object(S.subprocess, "run", side_effect=smart_run):
            made = S.replan_unserved()
        ok = check("the real hard doc is replanned, the phantom is not", made == 1 and len(cmds) == 1)
        txt = " ".join(str(x) for x in (cmds[0] if cmds else []))
        ok &= check("the replan names the master doc only",
                    hardpath("HARDREAL") in txt and "HARDPHANTOM" not in txt)
    finally:
        C.MAIN, S.log = saved
    return ok


def main():
    ok = True
    for fn in (test_failed_filing_of_a_new_doc_leaves_nothing,
               test_failed_filing_of_a_tracked_doc_keeps_its_edits_unstaged,
               test_land_doc_filing_during_a_merge_leaves_nothing_and_keeps_the_tip,
               test_a_merge_that_clears_during_the_wait_lets_the_commit_through,
               test_feed_queues_only_docs_master_has,
               test_replan_skips_docs_master_does_not_have):
        with tempfile.TemporaryDirectory() as tmp:
            ok &= fn(tmp)
    print("all passed" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
