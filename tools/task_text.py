#!/usr/bin/env python3
"""The task a worker gets for one bug doc, built from the doc's path alone.

    python3 tools/task_text.py bugs/mid/CODEGEN_foo.md          # the attempts on the doc, and the task it would get
    python3 tools/task_text.py bugs/mid/CODEGEN_foo.md --json   # the same, as data

A doc is keyed by its file name (without .md): the registry (.git/control/tasks.json) records each attempt's
branch under a claim `bug:<name>`, so every attempt on a doc is found from the doc's path, whatever the branch
was named. A fresh worker starts from the newest attempt that has commits not on master (so it builds on that
work), or from master when there is none. The text below is the one place the worker's instructions live; the
swarm (tools/swarm.py) uses this same module to queue every task.
"""
import argparse, glob, json, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import control as C

# The worker's instructions. Edit here; the swarm picks the change up on its next task.
INSTRUCTIONS = (
    "Fix the bug in %(where)s at its ROOT CAUSE. Read the doc's Status/next step first; it may already be fixed "
    "on master (then delete the doc with a pinning test, or report). QUICK tests only: write a small regression "
    "test that FAILS before your fix and passes after (next to the existing tests for that area), and run just "
    "that test plus the one existing test file that covers the code you touched, each wrapped in python3 "
    "tools/memslot.py --gb 8 --label x --. No gate, no stdlib sweep, no self-host build: an integrator gates on "
    "the stdlib compile after you land. The doc's `## Done when` section names the quick test that proves the bug fixed; if the doc has "
    "none, add one in your commit. Delete the doc (git rm, then python3 tools/dangling_doc_refs.py --ratchet) only "
    "in the commit where that named test passes. Commit, end with a clean tree and the CONTROL-STATUS line."
)
# Added when the branch the worker starts from deleted the doc.
DELETED = (
    "That branch deleted the doc, which is not proof the bug is fixed. The doc on master stands: read %(doc)s there "
    "for the bug's status and its Done when test, and keep the bug open until that test passes. "
)
# Prepended when the worker starts from an earlier attempt's branch.
CONTINUE = (
    "An earlier attempt left %(ahead)d commit(s) on branch %(branch)s, which you start from. Read `git log "
    "master..HEAD` and `git diff master...HEAD` first. "
)
# The RESCUE worker's instructions: a dead attempt's unlanded work whose origin doc is NOT on
# master. The doc's absence decides NOTHING — a doc can have been RENAMED (class moves and human
# renames keep most of the stem), deleted as fixed by work outside the swarm with no test-case
# verdict, or never landed from a branch at all. The verdict is the bug's TEST CASE run against
# the CURRENT master, and any work that survives the verdict moves to the current top of the tree
# before it lands. The evidence pointers the survey found go in %(evidence)s.
RESCUE = (
    "You are RESCUING work a dead attempt left behind: branch %(branch)s carries %(ahead)d commit(s) "
    "master does not (its worktree was %(worktree)s). %(origin)s FIRST get the verdict from the bug's "
    "TEST CASE against the CURRENT master: %(evidence)s If that test PASSES on master, the work is "
    "landed — rescue nothing: `git reset --hard master` so the cleanup pass can remove the tree, then "
    "report. If it FAILS or no test can be found, the work is OUTSTANDING: bring it current FIRST — "
    "rebase the branch onto the current master tip (conflicts are expected; earlier ADAPT/decision "
    "commits in this branch family record what prior rounds tried) — then fix at its ROOT CAUSE and "
    "pin a test that FAILS before the fix and passes after. Land through the normal DONE flow; the "
    "integrator gates. Never delete a doc on a branch's word. When there is no work left to gain from "
    "the worktree, leave it clean and report — deleting the tree and the task is the swarm's cleanup "
    "pass, not yours. Commit, end with a clean tree and the CONTROL-STATUS line."
)


def key(doc_or_path):
    """'bugs/mid/CODEGEN_foo.md' or 'mid/CODEGEN_foo' -> ('mid/CODEGEN_foo', 'CODEGEN_foo')."""
    d = doc_or_path.replace("\\", "/")
    if d.startswith("bugs/"):
        d = d[len("bugs/"):]
    if d.endswith(".md"):
        d = d[:-3]
    return d, d.rsplit("/", 1)[-1]


def attempts(base):
    """Every registry task that claims this doc, oldest first, each with its branch, state and commits not on master."""
    out = []
    for name, t in C.load().items():
        if "bug:" + base in t.get("claims", []) and t.get("branch"):
            out.append({"task": name, "branch": t["branch"], "state": C.state_of(t), "ahead": C.ahead(t),
                        "started": t.get("started", "")})
    return sorted(out, key=lambda a: a["started"])


def start_from(base):
    """The attempt furthest along: the most commits not on master among those not integrated (ties go to the newer).
    A chain's later rounds are cumulative, so this is the one a fresh worker should build on. Recency is not enough:
    a later one-commit attempt would shadow the round that carries the work."""
    live = [a for a in attempts(base) if a["state"] != "integrated" and a["ahead"] > 0]
    return max(live, key=lambda a: (a["ahead"], a["started"])) if live else None


def doc_on(branch, base):
    """Where the doc sits on BRANCH (bugs/<dir>/<base>.md, never formal's), or None when the branch no longer has it."""
    r = subprocess.run(["git", "ls-tree", "-r", "--name-only", branch, "--", "bugs"], capture_output=True, text=True,
                       cwd=C.MAIN)
    for p in r.stdout.split():
        if (p == "bugs/%s.md" % base or p.endswith("/%s.md" % base)) and not p.startswith("bugs/formal/"):
            return p
    return None


# A doc whose last attempts changed no code (only its own bugs/ doc or TASK.md) is making no progress. After this many
# such attempts in a row the feeder stops re-feeding it, and a person decides. Progress is code outside bugs/ and TASK.md.
NO_PROGRESS_LIMIT = 3


def code_moved(branch):
    """Whether BRANCH changes any file outside bugs/ and TASK.md, relative to master."""
    r = subprocess.run(["git", "diff", "--name-only", "master...%s" % branch], capture_output=True, text=True, cwd=C.MAIN)
    return any(not (p.startswith("bugs/") or p == "TASK.md") for p in r.stdout.split())


def no_progress_streak(attempt_list, moved=None):
    """How many of the NEWEST attempts in a row changed no code. Stops at the first attempt that did (newest first)."""
    moved = moved or (lambda a: code_moved(a["branch"]))
    n = 0
    for a in reversed(attempt_list):
        if moved(a):
            break
        n += 1
    return n


def no_progress_reason(base):
    """The feeder's stop for a doc whose last NO_PROGRESS_LIMIT attempts made no code change, or None."""
    n = no_progress_streak(attempts(base))
    if n >= NO_PROGRESS_LIMIT:
        return ("no progress: its last %d attempt(s) changed no code outside bugs/ and TASK.md; "
                "a person decides what it needs" % n)
    return None


def rename_candidates(base):
    """Docs on master whose stem is CLOSE to `base` — a gone doc may have been RENAMED, not fixed: a class
    move keeps the stem whole, and a human rename usually keeps most of it. Substring in either
    direction, or three or more shared name tokens; master's worktree IS the tree, so this is a glob
    and a string test, no git."""
    core = base.lower()
    toks_b = set(t for t in re.split(r"[^a-z0-9]+", core) if t)
    out = []
    for p in glob.glob(os.path.join(C.MAIN, "bugs", "**", "*.md"), recursive=True):
        stem = os.path.basename(p)[:-3].lower()
        if not stem or stem == core:
            continue
        toks_s = set(t for t in re.split(r"[^a-z0-9]+", stem) if t)
        if core in stem or stem in core or len(toks_b & toks_s) >= 3:
            out.append(os.path.relpath(p, C.MAIN))
    return sorted(out)


def branch_test_files(branch):
    """The test files BRANCH adds or changes relative to master — the most concrete artifact a dead
    attempt left when its doc is gone: the attempt's own tests are the candidate 'test case' the
    rescue worker runs against current master."""
    r = subprocess.run(["git", "diff", "--name-only", "master..." + branch],
                       capture_output=True, text=True, cwd=C.MAIN)
    if r.returncode != 0:
        return []
    return [p for p in r.stdout.split() if "test" in os.path.basename(p)]


def rescue_plan(branch, ahead, worktree, base, candidates, tests, deleted_on_master, is_bug=True):
    """The rescue worker's task text: the TEST-CASE verdict first (the doc's absence decides nothing —
    a gone doc may be renamed, fixed outside the swarm, or never landed), currency second (the branch
    is old; the work moves to the current master tip before it lands), and the no-work-gain path last
    (reset to master, clean tree, the swarm's cleanup removes it). EVIDENCE names the pointers the
    survey gathered: the rename candidates, the branch's own test files, and whether master's history
    shows the doc deleted. is_bug=False is a gate:/task: family — there is no doc to lose, and the
    text must not name a bugs/ path that never existed."""
    ev = []
    if candidates:
        ev.append("the doc may exist on master under a renamed name — search bugs/ for these first: %s"
                  % ", ".join(candidates))
    if tests:
        ev.append("the branch's own added/changed test files are the most concrete candidate: %s"
                  % ", ".join(tests[:6]))
    if deleted_on_master:
        ev.append("master's history shows a bugs/ doc with this stem DELETED — find the deleting commit; "
                  "if it landed a passing test, the bug is fixed and you rescue nothing")
    if not ev:
        ev.append("no doc by this name ever existed on master: the attempt's own commits are the evidence "
                  "— read `git log master...%s` and `git diff master...%s`, and run the tests they added"
                  % (branch, branch))
    if is_bug:
        origin = ("Its origin doc is not on master at bugs/%s.md — it may have been renamed, deleted as "
                  "fixed by work outside the swarm, or never landed from a branch. A missing doc is NOT "
                  "evidence the bug is fixed." % base)
    else:
        origin = ("It is a %s-family task: there is no bug doc — the work is defined by the branch's "
                  "commits and tests." % base)
    return RESCUE % {"branch": branch, "ahead": ahead, "worktree": worktree or "(gone)",
                     "origin": origin, "evidence": "; ".join(ev)}


def plan(doc_or_path, continue_from=None):
    """Everything a worker needs for one doc: where it starts, where the doc is there, and the task text. CONTINUE_FROM
    names the branch of a round the swarm is continuing; otherwise the newest unlanded attempt is used."""
    doc, base = key(doc_or_path)
    master_path = "bugs/%s.md" % doc
    if continue_from:
        start = {"branch": continue_from, "ahead": C.ahead({"branch": continue_from})}
    else:
        start = start_from(base)
    path, ahead, deleted = None, 0, False
    if start:
        path = doc_on(start["branch"], base)
        ahead = start["ahead"]
        # A branch that deleted the doc has claimed the bug fixed without a passing Done-when test. That claim is not
        # evidence: the doc on master still stands, so the worker starts from the branch's code, reads the doc on master,
        # and the bug stays open until the named test passes.
        deleted = path is None
    where = path or master_path
    text = (CONTINUE % {"ahead": ahead, "branch": start["branch"]} if start else "")
    if deleted:
        text += DELETED % {"doc": master_path}
    text += INSTRUCTIONS % {"where": where}
    return {"doc": doc, "base": base, "master_path": master_path, "attempts": attempts(base),
            "start_branch": start and start["branch"], "start_path": where, "ahead": ahead, "deleted": deleted,
            "text": text}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("doc", help="the bug doc, e.g. bugs/mid/CODEGEN_foo.md")
    ap.add_argument("--json", action="store_true", help="print the plan as JSON")
    a = ap.parse_args()
    p = plan(a.doc)
    if a.json:
        print(json.dumps(p, indent=1))
        return
    print("doc:       %s" % p["master_path"])
    print("attempts:  %d" % len(p["attempts"]))
    for t in p["attempts"]:
        print("  %-14s %-3d commit(s) not on master  %s  (%s)" % (t["state"], t["ahead"], t["branch"], t["task"]))
    print("starts:    %s" % (p["start_branch"] or "master"))
    print("doc there: %s" % p["start_path"])
    print("\nTASK TEXT:\n%s" % p["text"])


if __name__ == "__main__":
    main()
