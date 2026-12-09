#!/usr/bin/env python3
"""The dead-work survey: dead attempts with unlanded commits whose origin doc is NOT on master.

    python3 tools/test_swarm_rescue.py

Those are the families nothing else picks up: the feeder globs bugs/ on master, so a gone doc
(RENAMED — class moves and human renames keep most of the stem — deleted as fixed by work outside
the swarm, or never landed from a branch at all) is invisible to it; continue_partial abandons the
attempt with "no bug doc left: it is fixed"; and cleanup refuses unmerged trees by design, so the
work rots in its worktree. The survey queues ONE rescue worker per claim family (the furthest-along
attempt leads, the way task_text.start_from continues a doc), capped per pass. The worker's first
job is the TEST-CASE verdict against current master — the doc's absence decides nothing — and
outstanding work rebases to the master tip before it lands.

Uses a temporary git tree and a temporary control registry (CONTROL_CTL_DIR), so the live registry
and bugs/ are never read or written."""
import json, os, subprocess, sys, tempfile
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import control as C
import swarm as S
import task_text as T


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    return cond


def docpath(stem):
    """A bugs/ path built, never written as a literal: this file's doc names are synthetic fixtures,
    and a literal `NAME.md` in source reads as a dangling citation to the estate ratchet."""
    return "bugs/" + stem + ".md"


class Env:
    """A temp repo on master + a temp registry dir, with the fixture helpers the survey needs."""

    def __init__(self, tmp):
        self.repo = os.path.join(tmp, "repo")
        self.ctl = os.path.join(tmp, "ctl")
        os.makedirs(os.path.join(self.repo, "bugs"))
        os.makedirs(self.ctl, exist_ok=True)
        self.k = 0
        self.logs = []
        self.g("init", "-q")
        self.g("symbolic-ref", "HEAD", "refs/heads/master")   # everything keys on `master`
        self.g("config", "user.email", "t@t")
        self.g("config", "user.name", "t")
        self._commit("README.md", "x\n", "init")

    def g(self, *a):
        return subprocess.run(["git", *a], cwd=self.repo, capture_output=True, text=True)

    def _commit(self, path, content, msg):
        p = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(content)
        self.g("add", "-A")
        self.g("commit", "-qm", msg)

    def branch(self, name, paths=("t.txt",), msg="attempt"):
        """A branch off master carrying one commit per path; returns its head."""
        self.g("checkout", "-q", "-b", name)
        for p in paths:
            self.k += 1
            self._commit(p, "content %d\n" % self.k, msg)
        head = self.g("rev-parse", "HEAD").stdout.strip()
        self.g("checkout", "-q", "master")
        return head

    def branch_at_master(self, name):
        """A branch that IS master: no commits of its own."""
        self.g("branch", name, "master")

    def advance(self, name, path="more.txt"):
        self.g("checkout", "-q", name)
        self.k += 1
        self._commit(path, "more %d\n" % self.k, "advance")
        head = self.g("rev-parse", "HEAD").stdout.strip()
        self.g("checkout", "-q", "master")
        return head

    def doc(self, path, content="# doc\n"):
        """A doc ON THE CURRENT BRANCH, committed: an uncommitted file would be swept into the next
        branch's `git add -A` and vanish from master's worktree — and the survey's doc/rename globs
        read the worktree, so a fixture doc must be committed where it is meant to be seen."""
        p = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(content)
        self.g("add", path)
        self.g("commit", "-qm", "doc: " + path)

    def task(self, name, branch, claims, cls="easy", pid=999999, exitcode="0",
             started="2026-12-01", worklog=None, state="running"):
        """A registry entry: `state` running + a dead pid + an exitcode file is how a dead worker
        looks to state_of (exited-ok/err); a hand-set state (abandoned, integrated, ...) passes
        through state_of untouched. The worktree is a real dir so verdict() can read it."""
        wt = os.path.join(self.repo, "..", "wt-" + name)
        os.makedirs(wt, exist_ok=True)
        open(os.path.join(wt, "exitcode"), "w").write(exitcode + "\n")
        if worklog is not None:
            open(os.path.join(wt, "work.log"), "w").write(worklog)
        reg_path = os.path.join(self.ctl, "tasks.json")
        reg = json.load(open(reg_path)) if os.path.exists(reg_path) else {}
        reg[name] = {"state": state, "pid": pid, "branch": branch, "worktree": wt,
                     "claims": claims, "cls": cls, "started": started, "model": "m"}
        json.dump(reg, open(reg_path, "w"), indent=1)

    def queue(self):
        d = os.path.join(self.ctl, "queue")
        return sorted(f for f in os.listdir(d)) if os.path.isdir(d) else []

    def queue_item(self, fname):
        return json.load(open(os.path.join(self.ctl, "queue", fname)))


def run_survey(env, st=None, cap=None, dry=False):
    """One survey pass with the module globals pointed at the temp env."""
    saved = (C.MAIN, S.state_path, S.log, S.BUSY, S.RESCUE_CAP, os.environ.get("CONTROL_CTL_DIR"))
    C.MAIN = env.repo
    S.state_path = lambda: os.path.join(env.repo, "..", "swarm_state.json")
    S.log = lambda *a, **k: env.logs.append(" ".join(str(x) for x in a))
    S.BUSY = {"names": set(), "claims": set()}
    os.environ["CONTROL_CTL_DIR"] = env.ctl
    if cap is not None:
        S.RESCUE_CAP = cap
    try:
        return S.survey_dead_work(st if st is not None else {}, dry_run=dry)
    finally:
        C.MAIN, S.state_path, S.log, S.BUSY, S.RESCUE_CAP, prev = saved
        if prev is None:
            os.environ.pop("CONTROL_CTL_DIR", None)
        else:
            os.environ["CONTROL_CTL_DIR"] = prev


def test_rescue_enqueued_and_deduped(tmp):
    """The core path: a dead attempt with commits and no doc on master queues ONE rescue whose text
    carries the three guarantees (test-case verdict first, rebase to the master tip, reset-to-master
    when there is nothing to gain), keyed by claim, deduped while it is queued, re-armed when the
    branch moves after the queue entry is gone."""
    env = Env(os.path.join(tmp, "a"))
    head = env.branch("work/bug-codegen-foo", paths=("tests/test_foo.py", "src/foo.py"))
    env.task("bug-codegen-foo", "work/bug-codegen-foo", ["bug:CODEGEN_foo"])
    st = {}
    ok = check("the survey queues one rescue", run_survey(env, st) == 1)
    files = env.queue()
    ok &= check("exactly one queue file", len(files) == 1)
    item = env.queue_item(files[0])
    txt = item["task"]
    ok &= check("the claim carries over", item["claims"] == ["bug:CODEGEN_foo"])
    ok &= check("the worker starts from the dead branch", item["base"] == "work/bug-codegen-foo")
    ok &= check("the class carries over", item["cls"] == "easy")
    ok &= check("the rescue meta tags the item (sync/restart exemption)",
                (item.get("meta") or {}).get("rescue") == "bug-codegen-foo")
    ok &= check("the name is spawn-legal", files[0] == "fix-rescue-codegen-foo.json")
    ok &= check("the verdict comes FIRST (test case, not the doc's absence)",
                txt.index("TEST CASE") < txt.index("OUTSTANDING"))
    ok &= check("the reset path is there (nothing to gain -> clean tree for cleanup)",
                "reset --hard master" in txt)
    ok &= check("currency is there (rebase onto the current master tip)", "master tip" in txt)
    ok &= check("the branch's own test file is the evidence", "tests/test_foo.py" in txt)
    ok &= check("the src file is NOT offered as a test", "src/foo.py" not in txt)
    ok &= check("the marker records the tip", st["rescued"]["bug:CODEGEN_foo"]["head"] == head)
    ok &= check("a second pass at the same tip queues nothing", run_survey(env, st) == 0)
    os.remove(os.path.join(env.ctl, "queue", files[0]))          # sync ate it (the pre-exemption bug)
    ok &= check("a vanished rescue task re-arms the family (the stale marker self-heals)",
                run_survey(env, st) == 1)
    os.remove(os.path.join(env.ctl, "queue", env.queue()[0]))
    env.advance("work/bug-codegen-foo")
    ok &= check("new commits on the branch re-arm the family", run_survey(env, st) == 1)
    return ok


def test_abandoned_but_unlanded_is_surveyed(tmp):
    """The swarm's own release markers do not erase the work: an abandoned attempt whose branch
    still carries commits, in a family whose doc is gone, is surveyed — the prelude-sort family's
    exact shape (every attempt abandoned, branches holding commits, the doc never on master)."""
    env = Env(os.path.join(tmp, "j"))
    head = env.branch("work/bug-prelude-9", paths=("tests/test_p.py",))
    env.task("bug-prelude-9", "work/bug-prelude-9", ["bug:CODEGEN_prelude_gone"], state="abandoned")
    st = {}
    ok = check("an abandoned attempt with unlanded commits is surveyed", run_survey(env, st) == 1)
    ok &= check("the marker records the tip", st["rescued"]["bug:CODEGEN_prelude_gone"]["head"] == head)
    # an INTEGRATED attempt is landed work, not rescue work (its own env: no marker to muddy it)
    env2 = Env(os.path.join(tmp, "j2"))
    env2.branch("work/bug-y", paths=("tests/test_y.py",))
    env2.task("bug-y-integrated", "work/bug-y", ["bug:CODEGEN_y_gone"], state="integrated")
    ok &= check("integrated (landed) is not surveyed", run_survey(env2, {}) == 0)
    return ok


def test_handled_rescue_task_blocks_requeue(tmp):
    """The marker blocks while its task EXISTS anywhere (queued, running, or landed) — a spent
    rescue chain is not re-queued by the survey; a person decides."""
    env = Env(os.path.join(tmp, "k"))
    head = env.branch("work/bug-x", paths=("tests/test_x.py",))
    env.task("bug-x-attempt", "work/bug-x", ["bug:CODEGEN_x_gone"])
    reg_path = os.path.join(env.ctl, "tasks.json")
    reg = json.load(open(reg_path))
    reg["fix-rescue-x"] = {"state": "integrated", "pid": 1, "claims": ["bug:CODEGEN_x_gone"],
                           "branch": "work/bug-x", "started": "2026-12-01", "model": "m"}
    json.dump(reg, open(reg_path, "w"))
    st = {"rescued": {"bug:CODEGEN_x_gone": {"head": head, "task": "fix-rescue-x"}}}
    return check("a rescue task in the registry (spent chain) blocks the family",
                 run_survey(env, st) == 0)


def test_sync_keeps_rescue_items(tmp):
    """control.py's stale-queue pruning removes queued tasks whose doc is gone — that is right for
    doc-keyed work and fatal for rescue work, whose premise IS the gone doc. The meta.rescue tag
    exempts it; the plain docless item next to it is still pruned."""
    import argparse, contextlib, io
    env = Env(os.path.join(tmp, "l"))
    qd = os.path.join(env.ctl, "queue")
    os.makedirs(qd, exist_ok=True)
    json.dump({"name": "fix-rescue-x", "claims": ["bug:CODEGEN_gone"], "base": "work/x",
               "task": "rescue it", "files": [], "needs": [], "added": 0, "pool": None,
               "only": False, "cls": "easy", "meta": {"rescue": "bug-x"}},
              open(os.path.join(qd, "fix-rescue-x.json"), "w"))
    json.dump({"name": "bug-plain-gone", "claims": ["bug:CODEGEN_plain_gone"], "base": "master",
               "task": "work", "files": [], "needs": [], "added": 0, "pool": None,
               "only": False, "cls": "easy", "meta": {}},
              open(os.path.join(qd, "bug-plain-gone.json"), "w"))
    saved = (C.MAIN, os.environ.get("CONTROL_CTL_DIR"))
    C.MAIN = env.repo
    os.environ["CONTROL_CTL_DIR"] = env.ctl
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            C.cmd_sync(argparse.Namespace(dry_run=False, restart_dead=False))
        out = buf.getvalue()
        ok = check("the rescue item survives sync's stale pruning",
                   os.path.exists(os.path.join(qd, "fix-rescue-x.json")))
        ok &= check("the plain docless item is still pruned",
                    not os.path.exists(os.path.join(qd, "bug-plain-gone.json")))
        ok &= check("sync reports the removal", "bug-plain-gone" in out)
    finally:
        C.MAIN, prev = saved
        if prev is None:
            os.environ.pop("CONTROL_CTL_DIR", None)
        else:
            os.environ["CONTROL_CTL_DIR"] = prev
    return ok


def test_rename_candidate_is_evidence(tmp):
    """A gone doc may be a RENAMED doc: the survey looks for close stems on master and names them in
    the worker's evidence — the test case may live under the new name."""
    env = Env(os.path.join(tmp, "b"))
    env.doc(docpath("CODEGEN_foo_v2"))    # the rename target, on master
    head = env.branch("work/bug-codegen-foo", paths=("tests/test_foo.py",))
    env.task("bug-codegen-foo", "work/bug-codegen-foo", ["bug:CODEGEN_foo"])
    st = {}
    ok = check("the family is surveyed (the exact-stem doc is NOT on master)", run_survey(env, st) == 1)
    txt = env.queue_item(env.queue()[0])["task"]
    ok &= check("the rename candidate is named in the evidence", docpath("CODEGEN_foo_v2") in txt)
    return ok


def test_doc_on_master_belongs_to_the_feed(tmp):
    """The doc IS on master: the feed/continue path owns the family — the survey stays out."""
    env = Env(os.path.join(tmp, "c"))
    env.doc(docpath("CODEGEN_foo"))
    env.branch("work/bug-codegen-foo", paths=("tests/test_foo.py",))
    env.task("bug-codegen-foo", "work/bug-codegen-foo", ["bug:CODEGEN_foo"])
    return check("a doc on master is not surveyed", run_survey(env, {}) == 0)


def test_no_commits_and_done_and_running_are_skipped(tmp):
    """retire_dead owns the no-commit dead workers, the integrator owns DONE work, and a running
    worker is not dead at all — the survey touches none of them."""
    env = Env(os.path.join(tmp, "d"))
    env.branch_at_master("work/bug-empty")
    env.task("bug-empty-attempt", "work/bug-empty", ["bug:CODEGEN_empty"])
    head = env.branch("work/bug-done", paths=("tests/test_done.py",))
    env.task("bug-done-attempt", "work/bug-done", ["bug:CODEGEN_done"],
             worklog="stuff\nCONTROL-STATUS: DONE\n")
    env.branch("work/bug-live", paths=("tests/test_live.py",))
    env.task("bug-live-attempt", "work/bug-live", ["bug:CODEGEN_live"], pid=os.getpid())
    return check("nothing eligible: no commits, DONE, and running are all skipped",
                 run_survey(env, {}) == 0)


def test_cap_and_two_families(tmp):
    """Two eligible families, cap 1: one queues, the other waits for the next pass."""
    env = Env(os.path.join(tmp, "e"))
    env.branch("work/bug-a", paths=("tests/test_a.py",))
    env.task("bug-a-attempt", "work/bug-a", ["bug:CODEGEN_a"])
    env.branch("work/bug-b", paths=("tests/test_b.py",))
    env.task("bug-b-attempt", "work/bug-b", ["bug:CODEGEN_b"], started="2026-12-02")
    st = {}
    ok = check("the cap holds at one", run_survey(env, st, cap=1) == 1)
    ok &= check("one family is marked", len(st["rescued"]) == 1)
    ok &= check("the next pass takes the waiting family", run_survey(env, st, cap=1) == 1)
    ok &= check("and then nothing is left", run_survey(env, st, cap=1) == 0)
    return ok


def test_gate_family_and_running_owner(tmp):
    """A gate:* claim (no doc exists for it at all) is surveyed on its branch tests alone; a family
    a RUNNING task holds is left to that task."""
    env = Env(os.path.join(tmp, "f"))
    env.branch("work/fix-gate-gimplerunner-1", paths=("tools/test_gimplerunner.py",))
    env.task("fix-gate-gimplerunner", "work/fix-gate-gimplerunner-1", ["gate:gimplerunner"], cls="mid")
    env.branch("work/bug-held", paths=("tests/test_held.py",))
    env.task("bug-held-dead", "work/bug-held", ["bug:CODEGEN_held"])
    env.task("bug-held-live", "work/bug-held-live", ["bug:CODEGEN_held"], pid=os.getpid())
    st = {}
    ok = check("only the gate family queues", run_survey(env, st) == 1)
    item = env.queue_item(env.queue()[0])
    txt = item["task"]
    ok &= check("the gate claim carries over", item["claims"] == ["gate:gimplerunner"])
    ok &= check("the gate class carries over", item["cls"] == "mid")
    ok &= check("no doc path is claimed for a gate", docpath("gimplerunner") not in txt)
    ok &= check("the branch's test file is the evidence", "tools/test_gimplerunner.py" in txt)
    ok &= check("the held family was left to its running task", "bug:CODEGEN_held" not in st["rescued"])
    return ok


def test_dry_run_writes_nothing(tmp):
    """--dry-run logs what would queue and touches neither the registry queue nor the state file."""
    env = Env(os.path.join(tmp, "g"))
    env.branch("work/bug-codegen-foo", paths=("tests/test_foo.py",))
    env.task("bug-codegen-foo", "work/bug-codegen-foo", ["bug:CODEGEN_foo"])
    st = {}
    ok = check("the dry run counts the family", run_survey(env, st, dry=True) == 1)
    ok &= check("nothing is queued", env.queue() == [])
    ok &= check("no marker is written", st["rescued"] == {})
    ok &= check("the log line says dry", any("rescue(dry)" in l for l in env.logs))
    return ok


def test_helpers_unit(tmp):
    """The evidence helpers on their own: rename closeness, test-file selection, plan assembly."""
    env = Env(os.path.join(tmp, "h"))
    env.doc(docpath("CODEGEN_foo"))
    env.doc(docpath("CODEGEN_foo_v2"))
    env.doc(docpath("alpha_beta_gamma_x"))
    env.doc(docpath("unrelated_thing"))
    C.MAIN = env.repo
    try:
        cands = T.rename_candidates("CODEGEN_foo")
        ok = check("the exact stem is not its own rename candidate",
                   docpath("CODEGEN_foo") not in cands)
        ok &= check("the renamed stem is a candidate", docpath("CODEGEN_foo_v2") in cands)
        ok &= check("three shared tokens make a candidate",
                    docpath("alpha_beta_gamma_x") in T.rename_candidates("alpha_beta_gamma_delta"))
        ok &= check("an unrelated doc is not", not any("unrelated" in c for c in cands))
        head = env.branch("work/x", paths=("tests/test_x.py", "src/y.py", "doc.md"))
        tests = T.branch_test_files("work/x")
        ok &= check("only the test file is offered", tests == ["tests/test_x.py"])
        wt = os.path.join(tmp, "wt")
        text = T.rescue_plan("work/x", 3, wt, "CODEGEN_foo", [docpath("CODEGEN_foo_v2")],
                             ["tests/test_x.py"], False)
        ok &= check("the plan names the branch, the commits and the worktree",
                    "work/x" in text and "3 commit" in text and wt in text)
        ok &= check("the plan names the evidence", "CODEGEN_foo_v2" in text and "tests/test_x.py" in text)
    finally:
        C.MAIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return ok


def main():
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        ok &= test_rescue_enqueued_and_deduped(tmp)
        ok &= test_rename_candidate_is_evidence(tmp)
        ok &= test_doc_on_master_belongs_to_the_feed(tmp)
        ok &= test_no_commits_and_done_and_running_are_skipped(tmp)
        ok &= test_cap_and_two_families(tmp)
        ok &= test_gate_family_and_running_owner(tmp)
        ok &= test_dry_run_writes_nothing(tmp)
        ok &= test_abandoned_but_unlanded_is_surveyed(tmp)
        ok &= test_handled_rescue_task_blocks_requeue(tmp)
        ok &= test_sync_keeps_rescue_items(tmp)
        ok &= test_helpers_unit(tmp)
    print("all passed" if ok else "FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())